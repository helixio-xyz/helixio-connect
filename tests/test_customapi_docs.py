"""docs/customapi.md is executed: its mapping loads, its Python samples run
against a server of the API, and what it states agrees with the code."""

import datetime
import pathlib
import re

import helixio as hlx
import pytest

from helixio_connect import CustomApiSource, Mapping, MappingError
from helixio_connect.customapi.conformance import check

ROOT = pathlib.Path(__file__).resolve().parents[1]
DOC = "docs/customapi.md"
FENCE = re.compile(r"```(\w+)\n(.*?)```", re.DOTALL)
LOCAL = "http://localhost:8000"


def blocks(language, path=DOC):
    text = (ROOT / path).read_text(encoding="utf-8")
    return [body for lang, body in FENCE.findall(text) if lang == language]


@pytest.fixture(autouse=True)
def no_default_source():
    yield
    hlx.set_data_source(None)


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """The documented mapping, saved as `desk-api.toml` in the cwd."""
    (mapping,) = [b for b in blocks("toml") if b.startswith("# desk-api.toml")]
    (tmp_path / "desk-api.toml").write_text(mapping, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path / "desk-api.toml"


@pytest.fixture
def server(api, desk):
    """The fake API holding today's value of every id the documented mapping names."""
    today = datetime.date.today()
    mapping = Mapping.load(desk, shipped=False)
    for i, row in enumerate(mapping.rows()):
        api.quote(
            row.security,
            3.6 + 0.01 * i if row.kind != "fx" else 1.0841,
            today,
            field=row.field,
            date_field=row.date_field,
        )
    return api


def test_the_documented_mapping_loads_as_a_customapi_mapping(desk):
    source = CustomApiSource(LOCAL, desk)
    assert [r.key for r in source.mapping.answerable_recipes()] == ["USD"]
    assert source.mapping.fx("EUR/USD").security == "eurusd"


def test_the_quick_start_runs_as_written_against_a_server(server, capsys):
    (quick,) = [b for b in blocks("python") if "set_data_source" in b]
    exec(quick.replace(LOCAL, server.url), {})
    printed = capsys.readouterr().out.strip()
    assert float(printed) != 0.0
    assert any(path == "/v1/reference" for path, _ in server.requests)


def test_the_token_sample_builds_a_source(desk):
    (sample,) = [b for b in blocks("python") if "token_env" in b]
    namespace = {"CustomApiSource": CustomApiSource}
    exec(sample, namespace)
    assert namespace["source"].token_env == "DESK_MD_TOKEN"


@pytest.mark.parametrize(
    "text",
    [
        '[rules]\nbond_quote_field = "close"\n',
        '[frequency]\n2 = "SemiAnnual"\n',
        '[[fx]]\npair = "EUR/USD"\nsecurity = "a,b"\n',
    ],
)
def test_each_documented_refusal_is_refused(tmp_path, text):
    path = tmp_path / "x.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(MappingError):
        CustomApiSource(LOCAL, path)


def test_the_documented_json_answers_are_what_the_fake_and_client_speak(api):
    reference, history, generic = [b for b in blocks("json") if '"data"' in b]
    assert "usd_sofr_ois_5y" in reference and '"date"' in history
    assert '"start"' in generic and '"end"' in generic
    (health,) = [b for b in blocks("json") if '"api"' in b]
    assert '"helixio-market-data"' in health and '"version": 1' in health


def test_the_documented_check_output_names_real_checks(server):
    today = datetime.date.today()
    results = check(server.url, known_id="usd_sofr_ois_5y", known_field="close", known_date=today)
    names = {r.name for r in results}
    (output,) = [b for b in blocks("text") if b.startswith("PASS")]
    for line in output.splitlines():
        if line.startswith("PASS"):
            assert line.split("  ", 1)[1].split(":")[0] in names
    assert f"{len(results)} passed, 0 failed, 0 skipped" in output


def test_the_generics_sample_answers_helixios_own_usd_recipe(api, tmp_path, monkeypatch):
    from http_fake import usd_curve

    import helixio_connect.bloomberg.source as source_module

    day = datetime.date(2026, 11, 16)
    monkeypatch.setattr(source_module, "_today", lambda: day)
    usd_curve(api, day)
    (sample,) = [b for b in blocks("toml") if b.startswith("# desk-api-generics.toml")]
    path = tmp_path / "desk-api-generics.toml"
    path.write_text(sample, encoding="utf-8")
    source = CustomApiSource(api.url, path)
    assert source.mapping.answerable_recipes() == []
    hlx.set_data_source(source)
    swap = hlx.templates.get("USD-SOFR-OIS").swap(day).with_fixed_rate(0.035).build()
    book = hlx.Book().add("SWAP-1", swap, 1.0)
    assert book.npv(as_of=day) != 0.0
    answered = {row[1] for row in book.last_fetch().to_rows() if row[2] == "answered"}
    assert {"USD:USD-SOFR-MeetingOIS", "USD:USD-SOFR-3M-FUT", "USD:USD-SOFR-DEPO"} <= answered


def test_the_documented_anchors_exist():
    text = (ROOT / DOC).read_text(encoding="utf-8")
    mapping = (ROOT / "docs/mapping.md").read_text(encoding="utf-8")
    for anchor in re.findall(r"mapping\.md#([a-z0-9-]+)", text):
        headings = [
            re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-")
            for h in re.findall(r"^#+ (.+)$", mapping, re.MULTILINE)
        ]
        assert anchor in headings, anchor
    own = [
        re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-")
        for h in re.findall(r"^#+ (.+)$", text, re.MULTILINE)
    ]
    for anchor in re.findall(r"\]\(#([a-z0-9-]+)\)", text):
        assert anchor in own, anchor
