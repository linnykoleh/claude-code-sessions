"""--json and --csv: plain JSON values, a schema version, and CSV that reads back to the same numbers."""

from __future__ import annotations

import csv
import io
import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from ccs.stat.render.export import dump_json, to_jsonable, write_csv


@dataclass(frozen=True)
class Money:  # the shape of metrics.aggregate.Money
    usd: float
    partial: bool


@dataclass(frozen=True)
class Row:
    label: str
    day: date
    cost: Money
    share: float
    ctx_p90: float | None
    weekly: list[float | None]


def test_to_jsonable_turns_dataclasses_dates_and_nan_into_plain_values():
    row = Row("project-alpha", date(2026, 11, 21), Money(12.4, False), math.nan, None, [1.5, None, math.inf])
    assert to_jsonable(row) == {
        "label": "project-alpha",
        "day": "2026-11-21",
        "cost": {"usd": 12.4, "partial": False},
        "share": None,
        "ctx_p90": None,
        "weekly": [1.5, None, None],
    }
    assert to_jsonable(datetime(2026, 11, 21, 9, 30, tzinfo=UTC)) == "2026-11-21T09:30:00+00:00"
    assert to_jsonable({date(2026, 11, 21): 3, (1, 14): 5}) == {"2026-11-21": 3, "1,14": 5}
    assert to_jsonable(frozenset({"b", "a"})) == ["a", "b"]
    assert to_jsonable(Path("/work/project-alpha")) == "/work/project-alpha"


def test_to_jsonable_rejects_objects_it_does_not_know():
    with pytest.raises(TypeError, match="object"):
        to_jsonable(object())


def test_dump_json_and_csv_round_trip():
    rows = [
        Row("project-alpha", date(2026, 11, 21), Money(412.1, False), 0.62, 0.71, [1.0, None]),
        Row("prøject-beta", date(2026, 11, 22), Money(2.5, True), 0.38, None, []),
    ]

    loaded = json.loads(dump_json({"projects": rows, "total": Money(414.6, True)}))
    assert list(loaded) == ["schema_version", "projects", "total"]
    assert loaded["schema_version"] == 1
    assert loaded["projects"] == [to_jsonable(row) for row in rows]
    assert loaded["total"] == {"usd": 414.6, "partial": True}
    assert "prøject-beta" in dump_json(rows)  # not escaped as ø
    assert json.loads(dump_json(rows)) == {"schema_version": 1, "data": [to_jsonable(row) for row in rows]}

    out = io.StringIO()
    write_csv([to_jsonable(row) for row in rows], out)
    text = out.getvalue()
    assert text.splitlines()[0] == "label,day,cost_usd,cost_partial,share,ctx_p90,weekly"
    back = list(csv.DictReader(io.StringIO(text)))
    assert back == [
        {"label": "project-alpha", "day": "2026-11-21", "cost_usd": "412.1", "cost_partial": "false",
         "share": "0.62", "ctx_p90": "0.71", "weekly": "[1.0, null]"},
        {"label": "prøject-beta", "day": "2026-11-22", "cost_usd": "2.5", "cost_partial": "true",
         "share": "0.38", "ctx_p90": "", "weekly": "[]"},
    ]
    assert [float(r["cost_usd"]) for r in back] == [412.1, 2.5]
    assert "\r" not in text


def test_a_payload_field_named_schema_version_never_replaces_the_version():
    loaded = json.loads(dump_json({"total": 1.0, "schema_version": 99}))
    assert list(loaded) == ["schema_version", "total"]
    assert loaded["schema_version"] == 1


def test_write_csv_takes_columns_from_all_rows_and_writes_nothing_for_no_rows():
    out = io.StringIO()
    write_csv([{"day": "2026-11-21", "cost": 1.0}, {"day": "2026-11-22", "tokens": 950}], out)
    assert out.getvalue() == "day,cost,tokens\n2026-11-21,1.0,\n2026-11-22,,950\n"

    empty = io.StringIO()
    write_csv([], empty)
    assert empty.getvalue() == ""


def test_write_csv_keeps_text_that_looks_like_a_formula_as_text_and_numbers_as_numbers():
    row = {"title": "=SUM(A1:A9)", "label": "+1", "path": "-2", "model": "@x", "detail": "\tlead", "cr": "\rx",
           "plain": "fix = bug - 2", "count": -3, "cost": -2.5, "share": 0.0, "weekly": [-1.0]}
    out = io.StringIO()
    write_csv([row], out)

    (back,) = csv.DictReader(io.StringIO(out.getvalue()))
    assert back == {"title": "'=SUM(A1:A9)", "label": "'+1", "path": "'-2", "model": "'@x", "detail": "'\tlead",
                    "cr": "'\rx", "plain": "fix = bug - 2", "count": "-3", "cost": "-2.5", "share": "0.0",
                    "weekly": "[-1.0]"}
