"""What the baseline tests compare: a mapping as resolved, and the
market data a source answers for a fixed demand on invented numbers.

`tests/golden/baseline.json` holds what `build` answers for the baseline
mapping files in `tests/golden/mappings-baseline/`. `build` runs on every test
run, and the two must agree.
"""

import contextlib
import dataclasses
import datetime
import json

DAY = datetime.date(2026, 11, 13)


def build(mapping_class, source_class, synthetic_transport, source_module, mapping=None):
    """A mapping and two fetches, as JSON-ready values. The mapping is the
    shipped one unless one is given: the tests give the baseline files, since
    the shipped GBP and EUR curves differ from them on purpose."""
    import helixio as hlx

    if mapping is None:
        mapping = mapping_class.load()
    out = {
        "rows": [dataclasses.asdict(row) for row in mapping.rows()],
        "recipes": [dataclasses.asdict(recipe) for recipe in mapping.recipes()],
        "credit": [dataclasses.asdict(entry) for entry in mapping.credit_entries()],
        "generic": [dataclasses.asdict(strip) for strip in mapping.generic_strips()],
        "entries": [dataclasses.asdict(entry) for entry in mapping.entries()],
    }
    keys = [("discount", recipe.key) for recipe in mapping.answerable_recipes()]
    keys += [("fx", row.key) for row in mapping.rows() if row.kind == "fx"]
    original = source_module._today
    try:
        # `live`: the date is today, read from reference data. `past`: the
        # date is four days old, read from its history.
        for label, today in (("live", DAY), ("past", DAY + datetime.timedelta(days=4))):
            source_module._today = lambda today=today: today
            source = source_class(mapping, transport=synthetic_transport(DAY, mapping))
            answers = []

            class Seen:
                def recipes(self, ask, source=source):
                    return source.recipes(ask)

                def fetch(self, demand, as_of, source=source, answers=answers):
                    answer = source.fetch(demand, as_of)
                    answers.append(answer)
                    return answer

            with contextlib.suppress(Exception):
                hlx.MarketContext(DAY).with_data_source(Seen()).fetch(keys)
            out[label] = [
                {
                    family: getattr(answer, family).to_dict()
                    for family in ("strips", "fixings", "fx", "credit")
                }
                for answer in answers
            ]
    finally:
        source_module._today = original
    return _comparable(json.loads(json.dumps(out, default=str, sort_keys=True)))


def _comparable(value):
    """`value` with each not-a-number written as text, so two builds compare equal."""
    if isinstance(value, float) and value != value:
        return "NaN"
    if isinstance(value, list):
        return [_comparable(item) for item in value]
    if isinstance(value, dict):
        return {key: _comparable(item) for key, item in value.items()}
    return value
