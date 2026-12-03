"""--json and --csv. to_jsonable turns view models (dataclasses, dates, Money) into plain JSON values,
dump_json adds the schema version, and write_csv writes table rows with nested values flattened into columns and
text that a spreadsheet would run as a formula kept as text. Both carry the same numbers as the screens,
unrounded."""

from __future__ import annotations

import csv
import json
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from datetime import date, time
from typing import IO, Any

SCHEMA_VERSION = 1
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")  # a cell that starts with one runs as a formula in a spreadsheet


def to_jsonable(obj: Any) -> Any:
    """A dataclass becomes a dict of its fields (Money → {"usd": …, "partial": …}); a date, datetime or time its
    ISO text; a NaN or infinite float None; a tuple a list; a set a sorted list; a path its text. Mapping keys
    become text: dates in ISO, tuples joined with ',' (a punch card's (weekday, hour) key → "1,14")."""
    if obj is None or isinstance(obj, bool | int | str):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, date | time):
        return obj.isoformat()
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_jsonable(getattr(obj, f.name)) for f in fields(obj)}
    if isinstance(obj, Mapping):
        return {_key(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [to_jsonable(item) for item in obj]
    if isinstance(obj, set | frozenset):
        return sorted(to_jsonable(item) for item in obj)
    if isinstance(obj, os.PathLike):
        return os.fspath(obj)
    raise TypeError(f"cannot write a {type(obj).__name__} object as JSON")


def _key(key: Any) -> str:
    if isinstance(key, tuple):
        return ",".join(_key(part) for part in key)
    value = to_jsonable(key)
    return value if isinstance(value, str) else json.dumps(value)


def dump_json(obj: Any) -> str:
    """The --json document: {"schema_version": 1, …the object's fields…}, or the object under "data" when it is
    not a mapping. The version comes first and is always ours, even when the object has a field of that name.
    Indented, not ASCII-escaped, never NaN."""
    payload = to_jsonable(obj)
    if not isinstance(payload, dict):
        payload = {"data": payload}
    document = {"schema_version": SCHEMA_VERSION, **payload}  # the literal puts the version first
    document["schema_version"] = SCHEMA_VERSION  # and this keeps it ours
    return json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False)


def write_csv(rows: Sequence[Mapping[str, Any]], file: IO[str]) -> None:
    """Rows as CSV with a header, columns in the order they first appear in any row. A nested value such as Money
    becomes one column per field (cost_usd, cost_partial); a list is one cell of JSON; None is an empty cell and
    booleans are true/false. Dataclass rows work too. No rows, no output.

    Text that starts with =, +, -, @, a tab or a carriage return gets a ' in front, so a spreadsheet shows it as
    text rather than running it as a formula: titles and project names come from transcripts, which a repository
    or a web page can write into (CSV injection). Numbers are written as they are, so -2 stays a number."""
    flat = [_flatten(to_jsonable(row)) for row in rows]
    columns = list(dict.fromkeys(name for row in flat for name in row))
    if not columns:
        return
    writer = csv.DictWriter(file, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for row in flat:
        writer.writerow({name: _cell(value) for name, value in row.items()})


def _flatten(row: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for name, value in row.items():
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{prefix}{name}_"))
        else:
            flat[f"{prefix}{name}"] = value
    return flat


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.startswith(_FORMULA_STARTS):
        return "'" + value
    return str(value)
