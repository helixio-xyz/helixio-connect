"""`TableSource`: quotes from a CSV file, a pandas DataFrame or a polars one."""

import csv
import datetime
import pickle
import re
import subprocess
import sys
from pathlib import Path

import helixio as hlx
import pandas as pd
import polars as pl
import pytest

import helixio_connect.bloomberg.source as source_module
from helixio_connect import (
    BloombergDummySource,
    IncompleteMarketData,
    TableError,
    TableSource,
)

D = datetime.date
DAY, BEFORE = D(2026, 9, 25), D(2026, 9, 24)
DOC = (Path(__file__).resolve().parents[1] / "docs/table.md").read_text(encoding="utf-8")
OIS = {"1Y": 3.80, "2Y": 3.65, "5Y": 3.60, "10Y": 3.75}
VOLS = {"ATM": 0.07, "25RR": -0.005, "25BF": 0.002, "10RR": -0.01, "10BF": 0.007}


def rows(day=DAY, skip=()):
    return [
        {"key": f"USD-SOFR-OIS:{tenor}", "date": day, "value": rate, "scale": 0.01}
        for tenor, rate in OIS.items()
        if tenor not in skip
    ]


def as_csv(table, path):
    names = list(dict.fromkeys(name for row in table for name in row))
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, names)
        writer.writeheader()
        writer.writerows(table)
    return path


@pytest.fixture(params=["csv", "pandas", "polars"])
def form(request, tmp_path):
    """A list of rows as each form a table may take."""
    return {
        "csv": lambda table: as_csv(table, tmp_path / "quotes.csv"),
        "pandas": pd.DataFrame,
        "polars": lambda table: pl.DataFrame(table, infer_schema_length=None),
    }[request.param]


def fetch(source, keys, day=DAY):
    return hlx.MarketContext(day).with_data_source(source).fetch(keys)


def npv(source, day=DAY):
    swap = hlx.templates.get("USD-SOFR-OIS").vanilla_swap(
        day, "5Y", fixed_rate=0.04, notional=1e8, side=hlx.products.Side.Receiver
    )
    book = hlx.Book().add("S", swap, 1.0)
    return book.attach_market(hlx.MarketContext(day).with_data_source(source)).npv()


class Seen:
    """A source with its demands and answers kept."""

    def __init__(self, inner):
        self.inner, self.seen, self.built = inner, [], []

    def recipes(self, ask):
        self.built += (specs := self.inner.recipes(ask))
        return specs

    def fetch(self, demand, as_of):
        self.seen.append(self.inner.fetch(demand, as_of))
        return self.seen[-1]


# --- pricing ------------------------------------------------------------------


def test_every_form_prices_alike_and_a_par_swap_is_worth_nothing(form):
    source = TableSource(form(rows()))
    assert npv(source) == pytest.approx(npv(TableSource(pd.DataFrame(rows()))), abs=1e-6)
    assert source.last_report.issues == ()
    par = hlx.templates.get("USD-SOFR-OIS").vanilla_swap(
        DAY, "5Y", fixed_rate=0.036, notional=1e8, side="payer"
    )
    market = hlx.MarketContext(DAY).with_data_source(source)
    assert hlx.Book().add("PAR", par, 1.0).attach_market(market).npv() == pytest.approx(0, abs=0.01)


def test_a_full_curve_prices_as_the_source_its_quotes_came_from(form, monkeypatch):
    monkeypatch.setattr(source_module, "_today", lambda: DAY)
    dummy = Seen(BloombergDummySource(seed=42))
    expected = npv(dummy)
    table = []
    for answer in dummy.seen:
        held = answer.strips.to_dict()
        for template, locator, value in zip(
            held["template"], held["locator"], held["value"], strict=True
        ):
            table.append({"key": f"{template}:{locator}", "date": DAY, "value": value})
    assert len({row["key"].split(":")[0] for row in table}) == 4
    source = TableSource(form(table))
    seen = Seen(source)
    assert npv(seen) == pytest.approx(expected, abs=1e-6)
    assert seen.built == [], "helixio's own recipe is used"
    assert {issue.reason for issue in source.last_report.substituted} == {
        "uses a convexity adjustment of zero"
    }


def test_every_other_family_is_answered(form):
    single = {"EUR/USD": 1.1, "AAPL US": 231.5, "CBOT-ZN-2027-03": 110.5}
    table = [{"key": k, "date": DAY, "value": v} for k, v in single.items()]
    table.append({"key": "USD-SOFR", "date": BEFORE, "value": 0.0431})
    table += [
        {"key": f"EUR-USD-FXVOL:{tenor}:{name}", "date": DAY, "value": vol}
        for tenor in ("1M", "3M")
        for name, vol in VOLS.items()
    ]
    source = TableSource(form(table))
    seen = Seen(source)
    fetch(
        seen,
        [
            ("fx", "EUR/USD"),
            ("equity_spot", "AAPL US"),
            ("future_price", "CBOT-ZN-2027-03"),
            ("fixing", "USD-SOFR@2026-09-24"),
            ("fx_vol", "EUR/USD"),
        ],
    )
    (answer,) = seen.seen
    assert answer.fx.to_dict() == {"pair": ["EUR/USD"], "rate": [1.1], "observed": [DAY]}
    assert [r[0] for r in answer.equity_spots.to_rows()] == ["AAPL US"]
    assert [r[0] for r in answer.future_prices.to_rows()] == ["CBOT-ZN-2027-03"]
    assert answer.fixings.to_dict()["date"] == [BEFORE]
    assert len(answer.fx_vols) == 10
    assert source.last_report.complete


def test_a_bond_is_valued_to_its_quote(form):
    isin = "US91282CJJ18"
    terms = {"coupon": 0.045, "frequency": "semiannual", "day_count": "ACT/ACT.ICMA"}
    spec = hlx.bonds.BondSpec(isin, "USD", D(2023, 11, 15), D(2033, 11, 15), **terms)
    source = TableSource(form([*rows(), {"key": isin, "date": DAY, "value": 98.5, "scale": 1.0}]))
    market = hlx.MarketContext(DAY).with_securities([spec]).with_data_source(source)
    market = market.fetch([("discount", "USD"), ("bond_quote", isin)])
    trade = hlx.products.callable_bond(spec.to_bond(), [], security_spread=isin)
    value = hlx.Book().add("B", trade, 1.0).attach_market(market).npv()
    assert market.bond_quote(isin)[0] == 98.5
    assert 98.5 < value < 101, "the clean quote plus accrued"


def undated(table):
    return [{name: value for name, value in row.items() if name != "date"} for row in table]


@pytest.mark.parametrize("date", [DAY, "2026-09-25", datetime.datetime(2026, 9, 25, 17, 0)])
def test_one_date_may_be_given_for_every_quote(form, date):
    source = TableSource(form(undated(rows())), date=date)
    assert npv(source) == npv(TableSource(pd.DataFrame(rows())))
    with pytest.raises(hlx.SnapshotError):
        npv(source, D(2026, 9, 28))


def test_a_table_with_no_date_at_all_is_refused(form):
    with pytest.raises(TableError, match=r"USD-SOFR-OIS:1Y has no date.*TableSource\(table, date="):
        TableSource(form(undated(rows())))


def test_the_date_given_fills_only_the_rows_without_one(form):
    fixing = {"key": "USD-SOFR", "date": BEFORE, "value": 4.31, "scale": 0.01}
    table = [{**row, "date": None} for row in rows()] + [fixing]
    source = TableSource(form(table), date=DAY)
    fetch(source, [("discount", "USD"), ("fixing", "USD-SOFR@2026-09-24")])
    assert source.last_report.issues == ()


def test_a_date_that_is_not_one_is_refused():
    with pytest.raises(TableError, match="the date is 'today', not a date"):
        TableSource(pd.DataFrame(undated(rows())), date="today")


def test_a_refresh_keeps_the_date_given(tmp_path):
    path = as_csv(undated(rows()), tmp_path / "quotes.csv")
    market = hlx.MarketContext(DAY).with_data_source(TableSource(path, date=DAY))
    market.fetch([("discount", "USD")]).refresh()


# --- gaps ---------------------------------------------------------------------


def test_a_tenor_held_on_another_date_is_refused_where_missing(form):
    table = form(rows(BEFORE) + rows(DAY, skip=("5Y",)))
    with pytest.raises(hlx.SourceError) as caught:
        npv(TableSource(table))
    assert isinstance(caught.value.__cause__, IncompleteMarketData)
    assert "USD-SOFR-OIS:5Y has no row on 2026-09-25; its last before then is 2026-09-24" in str(
        caught.value
    )
    accepting = TableSource(table, incomplete="warn")
    npv(accepting)
    assert [issue.key for issue in accepting.last_report.omitted] == ["USD-SOFR-OIS:5Y"]


def test_an_empty_value_is_missing_and_never_zero(form):
    table = rows()
    table[2]["value"] = None
    with pytest.raises(hlx.SourceError, match="USD-SOFR-OIS:5Y has a row with no value"):
        npv(TableSource(form(table)))


@pytest.mark.parametrize("day", [D(2026, 9, 28), BEFORE])
def test_nothing_is_carried_to_another_date(day):
    source = TableSource(pd.DataFrame(rows()))
    with pytest.raises(hlx.SnapshotError):
        npv(source, day)
    assert [i.key for i in source.last_report.omitted] == ["USD-SOFR-OIS"]


def test_an_unheld_quote_is_a_gap():
    source = TableSource(pd.DataFrame(rows()))
    with pytest.raises(hlx.SnapshotError):
        fetch(source, [("fx", "EUR/USD"), ("fixing", "USD-SOFR@2026-09-24")])
    assert [(i.key, i.reason) for i in source.last_report.omitted] == [
        ("USD-SOFR@2026-09-24", "is not in the table"),
        ("EUR/USD", "is not in the table"),
    ]


def test_a_meeting_that_has_passed_is_not_missing():
    window = "USD-SOFR-MeetingOIS:{}"
    past = {"key": window.format("2026-07-30 - 2026-09-17"), "date": D(2026, 8, 3), "value": 0.04}
    now = {"key": window.format("2026-10-29 - 2026-12-10"), "date": DAY, "value": 0.038}
    source = TableSource(pd.DataFrame([past, now, *rows()]).fillna({"scale": 1.0}))
    npv(source)
    assert source.last_report.issues == ()


# --- the source ---------------------------------------------------------------


def test_a_refresh_reads_a_csv_file_again(tmp_path):
    path = as_csv(rows(), tmp_path / "quotes.csv")
    source = TableSource(path)
    market = hlx.MarketContext(DAY).with_data_source(source).fetch([("discount", "USD")])
    as_csv([{**row, "value": row["value"] + 1} for row in rows()], path)
    before, after = market.discount("USD"), market.refresh().discount("USD")
    assert after.discount(D(2031, 9, 25)) < before.discount(D(2031, 9, 25))


def test_a_dataframe_changed_later_does_not_change_the_source():
    frame = pd.DataFrame(rows())
    source = TableSource(frame)
    held = npv(source)
    frame["value"] = 9.0
    assert npv(source) == held


def test_it_pickles_with_its_quotes_and_compares_by_them():
    source = TableSource(pd.DataFrame(rows()))
    npv(source)
    again = pickle.loads(pickle.dumps(source))
    assert again == source and again.last_report is None and npv(again) == npv(source)
    assert source != TableSource(pd.DataFrame(rows(BEFORE)))
    assert source != TableSource(pd.DataFrame(rows()), incomplete="warn")


def test_importing_connect_imports_no_dataframe_library():
    code = "import sys, helixio_connect; assert not {'pandas', 'polars'} & set(sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True)


# --- reading ------------------------------------------------------------------


@pytest.mark.parametrize(
    "dates",
    [
        pd.to_datetime(["2026-09-25"] * 4),
        ["2026-09-25"] * 4,
        pd.array(["2026-09-25"] * 4, dtype="string"),
    ],
)
def test_pandas_dates_may_be_timestamps_or_text(dates):
    assert npv(TableSource(pd.DataFrame(rows()).assign(date=dates))) == npv(
        TableSource(pd.DataFrame(rows()))
    )


def test_missing_values_of_each_library_are_missing():
    nullable = pd.DataFrame(rows()).astype({"value": "Float64"})
    nullable.loc[2, "value"] = pd.NA
    table = rows()
    table[2]["value"] = float("nan")
    nan = pl.DataFrame(table)
    for table in (nullable, nan):
        with pytest.raises(hlx.SourceError, match="5Y has a row with no value"):
            npv(TableSource(table))


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"value": "n/a"}, "the value is 'n/a', not a number"),
        ({"value": float("inf")}, "the value is infinite"),
        ({"date": "25/09/2026"}, "the date is '25/09/2026', not a date"),
        ({"date": None}, "USD-SOFR-OIS:5Y has no date; add a date column, or give one"),
        ({"key": None}, "the key is None"),
        ({"key": "USD-SOFR-OSI:5Y"}, "USD-SOFR-OSI is not a template"),
        ({"key": "USD-SOFR-OIS:1Y"}, "USD-SOFR-OIS:1Y already has a row on 2026-09-25"),
    ],
)
def test_a_row_that_cannot_be_read_is_refused_by_its_place(change, said, tmp_path):
    table = rows()
    table[2] |= change
    with pytest.raises(TableError, match="row 2: ") as caught:
        TableSource(pd.DataFrame(table))
    assert said in str(caught.value)
    with pytest.raises(TableError, match="line 4: ") as caught:
        TableSource(as_csv(table, tmp_path / "quotes.csv"))
    assert said in str(caught.value)


def test_a_table_without_its_columns_is_refused(form):
    with pytest.raises(TableError, match="no 'value' column.*and has key, date, close"):
        TableSource(form([{"key": "EUR/USD", "date": DAY, "close": 1.1}]))


def test_a_spreadsheets_csv_is_read(tmp_path):
    path = tmp_path / "quotes.csv"
    path.write_bytes(b"\xef\xbb\xbfkey,date,value,note\r\nEUR/USD,2026-09-25,1.1,desk\r\n,,,\r\n")
    fetch(TableSource(str(path)), [("fx", "EUR/USD")])


@pytest.mark.parametrize("table", [None, [1], {"key": []}, pl.LazyFrame(rows())])
def test_anything_else_is_not_a_table(table):
    with pytest.raises(TypeError, match="CSV file, a pandas DataFrame or a polars DataFrame"):
        TableSource(table)


# --- docs/table.md ------------------------------------------------------------


def test_the_documented_example_and_csv_price_alike(capsys, tmp_path):
    (example,) = re.findall(r"```python\n(.*?)```", DOC, re.S)
    scope = {"__name__": "__docs__"}
    exec(compile(example, "docs/table.md", "exec"), scope)
    printed = float(capsys.readouterr().out)
    (sample,) = re.findall(r"```csv\n(.*?)```", DOC, re.S)
    path = tmp_path / "quotes.csv"
    path.write_text(sample)
    assert npv(TableSource(path, date=DAY)) == pytest.approx(printed)
    hlx.set_data_source(None)


def test_the_documented_keys_are_ones_helixio_takes():
    table = [
        {"key": key, "date": DAY, "value": value}
        for key, value in {
            "USD-SOFR-MeetingOIS:2026-10-29 - 2026-12-10": 0.038,
            "USD-SOFR-3M-FUT:2026-12": 96.4,
            "USD-SOFR-OIS:5Y": 0.036,
            "EUR-USD-FXSWAP:3M": 1.105,
            "EUR/USD": 1.1,
        }.items()
    ]
    assert all(f"`{row['key']}`" in DOC for row in table)
    fetch(TableSource(pd.DataFrame(table)), [("discount", "USD"), ("discount", "EUR-CSA-USD")])
