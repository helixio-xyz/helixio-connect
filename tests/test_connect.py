"""What helixio-connect states for itself: agreement with the baseline mapping,
no cache, and no Bloomberg library needed."""

import datetime
import json
import pathlib
import sys

import helixio as hlx
import pytest
from golden_build import build

import helixio_connect.bloomberg.source as source_module
from helixio_connect import (
    BloombergError,
    BloombergSource,
    Mapping,
    XbbgTransport,
    synthetic_transport,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
GOLDEN = json.loads((ROOT / "tests" / "golden" / "baseline.json").read_text(encoding="utf-8"))
D = datetime.date
PAST = D(2026, 11, 13)


# --- agreement with the baseline ----------------------------------------------------


#: Settings the baseline does not state, with the value that means the same as
#: leaving them out. A strip holding that value is compared without it; one
#: holding any other value keeps it, and the comparison fails.
UNSTATED = {
    "generic": {"dates": ("decision", None), "roll_days": (0, None)},
    # A fixed futures pillar's convexity settings, at what an unstated setting
    # holds.
    "rows": {
        "convexity_field": (None,),
        "convexity_scale": (0.0001,),
        "convexity_model": (None,),
    },
}


def as_baseline(part, items):
    """`items` of one resolved part, without the settings the baseline does not
    state where they hold the value that means the same."""
    dropped = UNSTATED.get(part, {})
    return [
        {k: v for k, v in item.items() if not (k in dropped and v in dropped[k])} for item in items
    ]


def baseline_mapping(documents=None):
    return Mapping.from_documents(documents if documents is not None else baseline_documents())


@pytest.fixture(scope="module")
def built():
    # The baseline files, not the shipped ones: the shipped GBP and EUR curves
    # differ from the baseline's on purpose (see the section on the shipped
    # mapping below).
    return build(Mapping, BloombergSource, synthetic_transport, source_module, baseline_mapping())


@pytest.mark.parametrize("part", ["rows", "recipes", "credit", "generic", "entries"])
def test_the_baseline_mapping_resolves_to_the_golden_file(built, part):
    assert as_baseline(part, built[part]) == GOLDEN[part]


@pytest.mark.parametrize("label", ["live", "past"], ids=["as-of-today", "as-of-a-past-date"])
def test_the_same_demand_gets_the_same_answer(built, label):
    assert GOLDEN[label], "the golden file holds an answer to compare with"
    assert built[label] == GOLDEN[label]


def test_the_baseline_check_sees_a_changed_scale():
    """A baseline scale edited by hand makes the comparison fail: the check is
    not vacuous."""
    baseline = baseline_documents()
    edited = [
        (
            name,
            text.replace("scale = 0.01", "scale = 0.02", 1) if name == "curves/ois.toml" else text,
        )
        for name, text in baseline
    ]
    assert edited != baseline
    changed = build(
        Mapping, BloombergSource, synthetic_transport, source_module, baseline_mapping(edited)
    )
    assert changed["rows"] != GOLDEN["rows"]


def test_an_unstated_setting_off_its_default_fails_the_comparison():
    baseline = baseline_documents()
    edited = [
        (
            name,
            text.replace('bank = "FED"', 'bank = "FED"\ndates = "effective"', 1)
            if name == "curves/meetings.toml"
            else text,
        )
        for name, text in baseline
    ]
    generic = resolved(baseline_mapping(edited))["generic"]
    assert as_baseline("generic", generic) != GOLDEN["generic"]


# --- no cache -----------------------------------------------------------------------


def test_a_past_date_fetched_twice_is_asked_of_bloomberg_once():
    fake = synthetic_transport(PAST)
    market = hlx.MarketContext(PAST).with_data_source(BloombergSource(transport=fake))
    market.fetch([("fx", "EUR/USD")])
    first = len(fake.requests)
    market.fetch([("fx", "EUR/USD")])
    assert first > 0 and len(fake.requests) == first


def test_with_no_cache_a_past_date_fetched_twice_is_asked_twice():
    fake = synthetic_transport(PAST)
    source = BloombergSource(transport=fake, cache=False)
    market = hlx.MarketContext(PAST).with_data_source(source)
    market.fetch([("fx", "EUR/USD")])
    first = len(fake.requests)
    market.fetch([("fx", "EUR/USD")])
    assert first > 0 and len(fake.requests) == 2 * first


def test_a_fetch_writes_no_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = BloombergSource(transport=synthetic_transport(PAST))
    hlx.MarketContext(PAST).with_data_source(source).fetch([("discount", "USD"), ("fx", "EUR/USD")])
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("argument", ["record", "recording", "offline"])
def test_an_argument_the_source_does_not_take_is_refused(argument):
    with pytest.raises(TypeError, match=argument):
        BloombergSource(**{argument: False})


# --- no Bloomberg library -----------------------------------------------------------


def test_a_live_request_with_no_bloomberg_library_names_the_extra(monkeypatch):
    monkeypatch.setitem(sys.modules, "xbbg", None)  # `import xbbg` now raises ImportError
    with pytest.raises(BloombergError, match=r"helixio-connect\[bloomberg\]"):
        XbbgTransport().reference(["EURUSD Curncy"], ["PX_LAST"])


def test_a_live_fetch_with_no_bloomberg_library_is_a_source_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "xbbg", None)
    market = hlx.MarketContext(PAST).with_data_source(BloombergSource())
    with pytest.raises(hlx.SourceError) as failure:
        market.fetch([("fx", "EUR/USD")])
    assert "helixio-connect[bloomberg]" in str(failure.value.__cause__)


def test_the_library_declares_xbbg_as_an_extra_only():
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert not any("xbbg" in requirement for requirement in project["dependencies"])
    assert any("xbbg" in r for r in project["optional-dependencies"]["bloomberg"])


# --- the baseline mapping files -----------------------------------------------------

BASELINE = ROOT / "tests" / "golden" / "mappings-baseline"


def baseline_documents():
    """The baseline mapping files, each stating every setting on its own strips
    and entries."""
    files = sorted(BASELINE.rglob("*.toml"), key=lambda p: p.relative_to(BASELINE).as_posix())
    return [(p.relative_to(BASELINE).as_posix(), p.read_text(encoding="utf-8")) for p in files]


def resolved(mapping):
    import dataclasses

    parts = {
        "rows": mapping.rows(),
        "recipes": mapping.recipes(),
        "credit": mapping.credit_entries(),
        "generic": mapping.generic_strips(),
        "entries": mapping.entries(),
    }
    return json.loads(
        json.dumps(
            {name: [dataclasses.asdict(item) for item in items] for name, items in parts.items()},
            default=str,
            sort_keys=True,
        )
    )


def test_the_baseline_files_resolve_to_the_golden_file():
    documents = baseline_documents()
    assert len(documents) == 15
    got = resolved(Mapping.from_documents(documents))
    for part in ("rows", "recipes", "credit", "generic", "entries"):
        assert as_baseline(part, got[part]) == GOLDEN[part], part


# --- the shipped mapping against the baseline ----------------------------------------

#: What the shipped mapping may state otherwise than the baseline: the GBP and
#: EUR own-collateral curves and the strips that feed them, the ZAR curve with
#: its JIBAR projection, and the strips and spots the baseline lacks, among
#: them the EUR/USD vol surface.
DIVERGES = {
    "recipes": {
        "GBP", "EUR", "ZAR", "PEN-CSA-USD",
        "ARS-CSA-USD", "KZT-CSA-USD", "VND-CSA-USD", "NGN-CSA-USD", "UAH-CSA-USD", "KES-CSA-USD",
    },
    "templates": {
        "GBP-SONIA-DEPO", "GBP-SONIA-MeetingOIS", "GBP-SONIA-3M-FUT", "GBP-SONIA-OIS",
        "EUR-ESTR-DEPO", "EUR-ESTR-MeetingOIS", "EUR-ESTR-3M-FUT", "EUR-ESTR-OIS",
    },
    "added templates": {
        "JPY-TONA-OIS", "CHF-SARON-OIS", "CAD-CORRA-OIS",
        "AUD-AONIA-OIS", "SEK-SWESTR-OIS", "NOK-NOWA-OIS",
        "CLP-USD-NDF", "COP-USD-NDF", "MYR-USD-NDF", "PHP-USD-NDF",
        "EUR-USD-FXVOL",
        "EUR-EURIBOR-6M-IRS",
        "DKK-DESTR-OIS", "ZAR-ZARONIA-OIS", "ILS-SHIR-OIS", "SGD-SORA-OIS",
        "THB-THOR-OIS", "INR-MIBOR-OIS", "TRY-TLREF-OIS",
        "USD-EFFR-OIS", "CHF-SARON-3M-FUT", "CAD-CORRA-3M-FUT",
        "USD-SOFR-1M-FUT", "USD-EFFR-1M-FUT",
        "EUR-EURIBOR-3M-FUT", "EUR-EURIBOR-3M-FRA",
        "EUR-EURIBOR-6M-FRA", "EUR-ESTR-EURIBOR-BASIS",
        "CAD-USD-CORRA-SOFR-BASIS", "AUD-BBSW-6M-IRS",
        "SEK-STIBOR-3M-IRS", "GBP-USD-SONIA-SOFR-BASIS",
        "EUR-EURIBOR-3M-6M-BASIS",
        "KRW-KOFR-OIS", "KRW-CD-NDS", "HKD-HIBOR-3M-IRS",
        "ZAR-JIBAR-3M-IRS", "PEN-USD-NDF", "CNH-HIBOR-3M-IRS",
        "NZD-NZIONA-OIS",
        "INR-MIBOR-NDS", "CNY-REPO-NDS", "TWD-TAIBOR-NDS",
        "CLP-ICP-NDS", "COP-IBR-NDS", "MYR-KLIBOR-NDS",
        "THB-THOR-NDS", "TRY-USD-CCS", "CNY-SHIBOR-3M-IRS", "SAR-SAIBOR-3M-IRS",
        "ARS-USD-NDF", "KZT-USD-NDF", "VND-USD-NDF", "NGN-USD-NDF", "UAH-USD-NDF", "KES-USD-NDF",
    },
    "added spots": {"USD/CLP", "USD/COP", "USD/MYR", "USD/PHP", "USD/PEN",
        "USD/ARS", "USD/KZT", "USD/VND", "USD/NGN", "USD/UAH", "USD/KES",
    },
    "added fixings": {
        "DKK-DESTR", "ZAR-ZARONIA", "ILS-SHIR", "SGD-SORA",
        "THB-THOR", "INR-MIBOR", "TRY-TLREF",
        "KRW-KOFR", "KRW-CD-3M", "HKD-HIBOR-3M", "ZAR-JIBAR-3M",
        "CNH-HIBOR-3M",
        "CNY-FR007-1W", "TWD-TAIBOR-3M", "BRL-CDI",
        "CLP-ICP", "COP-IBR", "MYR-KLIBOR-3M",
        "US-CPI-U", "UK-RPI", "EUR-HICPXT", "FR-CPI", "CNY-SHIBOR-3M", "SAR-SAIBOR-3M",
        "IT-FOI", "PL-CPI", "ZA-CPI", "TR-CPI",
    },
    "added futures": {
        "EUREX-FGBS", "EUREX-FGBM", "EUREX-FGBL", "EUREX-FGBX", "EUREX-FOAT", "EUREX-FBTP",
        "ICE-R",
    },
    # The call-schedule rule for callable bonds: two reference fields and two rules;
    # and the corporates' day counts.
    "added entries": {
        ("bond_fields", "perpetual"), ("bond_fields", "coupon_type"),
        ("rules", "bond_answer_callables"), ("rules", "bond_call_schedule_field"),
        ("day_count", "30/360"), ("day_count", "30/360 NON-EOM"), ("day_count", "ISMA-30/360"),
        # The switch of a fixed-to-floating bond: three fields and two tables.
        ("bond_fields", "switch_date"), ("bond_fields", "floating_index"),
        ("bond_fields", "floating_margin"), ("fixed_to_floating_calc_type", "1010"),
        ("floating_index", "SOFRRATE"),
        # Emerging-market sovereigns: SAGB, TURKGB, EGYTB, NGOMOB and NONEOM eurobonds.
        ("rules", "bond_cash_flow_field"), ("bond_fields", "previous_coupon"),
        ("day_count", "ISMA-30/360 NONEOM"), ("day_count", "ACT/365"),
        ("calc_type", "368"), ("calc_type", "990"), ("calc_type", "1014"), ("calc_type", "1280"),
        ("calc_type_day_count", "368"), ("calc_type_day_count", "1280"),
        ("coupon_step_days", "1014"), ("discount_quoted_calc_type", "1280"),
        # Japanese government bonds.
        ("calc_type", "51"), ("calc_type_day_count", "51"),
        # US Treasury bills and post-auction street-convention notes and bonds.
        ("calc_type", "5"), ("calc_type", "102"), ("calc_type_day_count", "5"),
        ("discount_quoted_calc_type", "5"),
        # Government benchmarks read off the sovereign curve's members.
        ("benchmarks", "ZAR"),
        # European government bonds (bond-coverage-next).
        ("day_count", "GERMAN:30/360"), ("day_count", "GER:30/360 NON-EOM"),
        ("day_count", "ACT/ACT NON-EOM"), ("day_count", "ACT/365 NON-EOM"),
        ("calc_type", "523"), ("calc_type", "1029"), ("calc_type", "71"), ("calc_type", "335"),
        ("calc_type", "356"),
        ("calc_type", "364"), ("calc_type", "439"), ("calc_type", "113"), ("calc_type", "183"),
        ("calc_type", "129"), ("calc_type", "760"), ("calc_type", "662"),
        ("calc_type_day_count", "183"),
        ("calc_type", "852"), ("calc_type", "1385"),
        ("calc_type", "1311"), ("rules", "bond_step_schedule_field"),
        ("rules", "bond_step_calc_types"),
        ("rules", "bond_sink_schedule_field"), ("bond_fields", "amount_issued"),
        ("calc_type", "77"), ("calc_type", "373"), ("bond_fields", "penultimate_coupon"),
        ("bond_fields", "next_call"), ("bond_fields", "next_call_price"),
        ("floating_index", "TSFR3M"), ("floating_index", "EUR003M"),
        # Inflation-linked bonds (bond-coverage-next).
        ("bond_fields", "reference_index"), ("bond_fields", "base_index"),
        ("calc_type_day_count", "1025"), ("coupon_step_days", "1350"),
        ("calc_type", "621"), ("calc_type", "1216"), ("calc_type", "864"), ("calc_type", "1103"),
        ("calc_type", "1143"), ("calc_type", "1561"), ("calc_type", "1203"), ("calc_type", "1025"),
        ("calc_type", "1350"),
        ("linker_calc_type", "621"), ("linker_calc_type", "1216"), ("linker_calc_type", "864"),
        ("linker_calc_type", "1103"), ("linker_calc_type", "1143"), ("linker_calc_type", "1561"),
        ("linker_calc_type", "1203"), ("linker_calc_type", "1025"), ("linker_calc_type", "1350"),
        ("inflation_index", "CPURNSA Index"), ("inflation_index", "UKRPI Index"),
        ("inflation_index", "CPTFEMU Index"), ("inflation_index", "FRCPXTOB Index"),
        ("inflation_index", "ITCPIUNR Index"), ("inflation_index", "POCPILB Index"),
        ("inflation_index", "SACPI Index"), ("inflation_index", "TUCPI Index"),
    },
}  # fmt: skip


def differences(shipped, baseline):
    """Each resolved item the two mappings do not share: a recipe by its key,
    a strip pillar or generic strip by its template, anything else by its
    content."""

    def identity(part, item):
        if part == "recipes":
            return ("recipe", item["key"])
        if part in ("rows", "generic") and item.get("template"):
            return ("template", item["template"])
        return (part, json.dumps(item, sort_keys=True))

    out = set()
    for part in ("rows", "recipes", "credit", "generic", "entries"):
        a = {json.dumps(i, sort_keys=True): i for i in as_baseline(part, shipped[part])}
        b = {json.dumps(i, sort_keys=True): i for i in as_baseline(part, baseline[part])}
        out |= {
            identity(part, item) for key, item in {**a, **b}.items() if (key in a) != (key in b)
        }
    return out


def allowed(difference):
    kind, name = difference
    if kind == "rows":
        row = json.loads(name)
        return (
            (row["kind"] == "fx" and row["key"] in DIVERGES["added spots"])
            or (row["kind"] == "fixing" and row["key"] in DIVERGES["added fixings"])
            or (row["kind"] == "future" and row["key"] in DIVERGES["added futures"])
        )
    if kind == "entries":
        entry = json.loads(name)
        return (entry["section"], entry["name"]) in DIVERGES["added entries"]
    if kind == "credit":
        # The single names: the baseline files hold Turkey alone, on six tenors
        # with its recovery from CDS_RECOVERY_RT. An index family is unchanged.
        return json.loads(name)["kind"] == "credit"
    return (kind == "recipe" and name in DIVERGES["recipes"]) or (
        kind == "template" and name in DIVERGES["templates"] | DIVERGES["added templates"]
    )


def test_the_shipped_mapping_differs_only_in_gbp_and_eur_and_the_added_strips():
    shipped = resolved(Mapping.load())
    baseline = resolved(baseline_mapping())
    assert {d for d in differences(shipped, baseline) if not allowed(d)} == set()


def test_every_added_template_spot_and_fixing_is_one_the_baseline_lacks():
    """The added rows are additions: none restates a key the baseline holds."""
    baseline = baseline_mapping()
    assert not DIVERGES["added templates"] & baseline.templates()
    assert not DIVERGES["added spots"] & {r.key for r in baseline.rows() if r.kind == "fx"}
    shipped = Mapping.load()
    assert DIVERGES["added templates"] <= shipped.templates()
    assert DIVERGES["added spots"] <= {r.key for r in shipped.rows() if r.kind == "fx"}
    fixings = {r.key for r in baseline.rows() if r.kind == "fixing"}
    assert not DIVERGES["added fixings"] & fixings
    assert DIVERGES["added fixings"] <= {r.key for r in shipped.rows() if r.kind == "fixing"}


def test_an_added_strip_changes_no_baseline_key():
    """Every key the baseline files hold, other than the GBP and EUR ones, resolves
    to the same security, field and scale in the shipped mapping."""
    gbp_and_eur = DIVERGES["templates"]

    def keyed(mapping):
        return {
            (r.kind, r.key): (r.security, r.field, r.scale)
            for r in mapping.rows()
            if r.template not in gbp_and_eur
        }

    baseline, shipped = keyed(baseline_mapping()), keyed(Mapping.load())
    assert len(baseline) > 300
    assert {k: shipped.get(k) for k in baseline} == baseline


def test_a_usd_pillar_edited_in_the_shipped_files_is_a_difference(monkeypatch):
    import helixio_connect.bloomberg.mapping as mapping_module

    shipped = mapping_module.shipped_files()
    edited = [
        (name, text.replace('5Y = "USOSFR5 Curncy"', '5Y = "DESK5 Curncy"'))
        for name, text in shipped
    ]
    assert edited != shipped
    monkeypatch.setattr(mapping_module, "shipped_files", lambda: edited)
    found = differences(resolved(Mapping.load()), resolved(baseline_mapping()))
    assert ("template", "USD-SOFR-OIS") in {d for d in found if not allowed(d)}


# --- the helixio this library needs -----------------------------------------------


def declared_helixio():
    """The lowest helixio `pyproject.toml` declares: the one place it is stated."""
    import re
    import tomllib

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    (requirement,) = [r for r in project["dependencies"] if re.match(r"helixio\b", r)]
    found = re.fullmatch(r"helixio\s*>=\s*([0-9.]+)", requirement.strip())
    assert found, f"the helixio requirement is stated as a lowest version: {requirement!r}"
    return tuple(int(part) for part in found[1].split("."))


def test_the_installed_helixio_is_at_least_the_declared_one():
    import helixio

    installed = tuple(int(part) for part in helixio.__version__.split(".")[:3])
    assert installed >= declared_helixio(), (
        f"helixio {helixio.__version__} is installed and pyproject.toml declares "
        f"{'.'.join(map(str, declared_helixio()))}"
    )


def test_every_template_the_shipped_mapping_names_is_registered():
    """A template the installed helixio lacks fails here by name, not on a
    user's first fetch."""
    import tomllib

    from helixio_connect.bloomberg.mapping import shipped_files

    named = set()
    for _, text in shipped_files():
        document = tomllib.loads(text)
        named |= set(document.get("strip", {}))
        for recipe in document.get("recipe", []):
            named |= {template for _, template in recipe.get("discount", [])}
            named |= {t for t in recipe.get("projection", {}).values() if t != "telescoping"}
    missing = []
    for template in sorted(named):
        try:
            hlx.templates.get(template)
        except ValueError:
            missing.append(template)
    assert named and not missing, f"the installed helixio registers none of {missing}"
    Mapping.load()
