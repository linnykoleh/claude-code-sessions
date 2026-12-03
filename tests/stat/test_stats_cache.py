"""The daily totals of Claude Code's stats-cache.json in the archive: versions that are understood, days that
stay when the file is rewritten without them, and copies kept in the imports folder."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from builders import stats_cache_object
from ccs.stat.ingest.stats_cache import import_stats_cache

SONNET = "claude-sonnet-4-5-20250929"
OPUS = "claude-opus-4-5-20251101"


@pytest.fixture
def imports(tmp_path):
    folder = tmp_path / "data" / "imports"
    folder.mkdir(parents=True)
    return folder


def rows(store):
    found = store.conn.execute("SELECT day, messages, sessions, tool_calls, tokens, tokens_by_model, tokens_version "
                               "FROM stats_cache_days ORDER BY day").fetchall()
    return {day: (m, s, t, tokens, None if by is None else json.loads(by), version)
            for day, m, s, t, tokens, by, version in found}


def test_stats_cache_v4_days_are_imported_and_merged_not_deleted(fake_claude, store, imports):
    fake_claude.stats_cache(stats_cache_object({
        "2026-03-06": (28, 1, 9, {SONNET: 3156}),
        "2026-03-12": (64, 2, 23, {SONNET: 8000, OPUS: 38}),
    }))

    assert import_stats_cache(store, fake_claude.root, imports) == 2
    assert rows(store) == {
        "2026-03-06": (28, 1, 9, 3156, {SONNET: 3156}, 4),
        "2026-03-12": (64, 2, 23, 8038, {SONNET: 8000, OPUS: 38}, 4),
    }
    assert import_stats_cache(store, fake_claude.root, imports) == 0

    # Claude Code recomputes the file: 03-06 is gone, 03-12 has more activity but fewer Sonnet tokens.
    fake_claude.stats_cache(stats_cache_object({
        "2026-03-12": (70, 2, 20, {SONNET: 7000, OPUS: 90}),
        "2026-03-13": (5, 1, 1, {OPUS: 12}),
    }))

    assert import_stats_cache(store, fake_claude.root, imports) == 2
    assert rows(store) == {
        "2026-03-06": (28, 1, 9, 3156, {SONNET: 3156}, 4),  # kept
        "2026-03-12": (70, 2, 23, 8090, {SONNET: 8000, OPUS: 90}, 4),  # the larger of each value
        "2026-03-13": (5, 1, 1, 12, {OPUS: 12}, 4),
    }
    assert import_stats_cache(store, fake_claude.root, imports) == 0


def test_stats_cache_token_versions_are_never_mixed_within_a_day(fake_claude, store, imports):
    """Version 4 counts input and output tokens, 5 cache tokens too, so the numbers of two versions are not
    comparable per model: the higher version's day is kept whole."""
    live = {
        "2026-07-10": (None, None, None, {SONNET: 300}),  # also in the backup, in version 4, with more tokens
        "2026-07-11": (None, None, None, {OPUS: 70}),
    }
    fake_claude.stats_cache(stats_cache_object(live, version=5, tokens_version=5))
    backup = {
        "2026-07-10": (None, None, None, {SONNET: 500, OPUS: 50}),
        "2026-07-11": (None, None, None, {OPUS: 90, SONNET: 10}),
        "2026-07-12": (None, None, None, {OPUS: 5}),
    }
    (imports / "stats-cache.backup.json").write_text(json.dumps(stats_cache_object(backup)))

    assert import_stats_cache(store, fake_claude.root, imports) == 3
    assert rows(store) == {
        "2026-07-10": (None, None, None, 300, {SONNET: 300}, 5),
        "2026-07-11": (None, None, None, 70, {OPUS: 70}, 5),
        "2026-07-12": (None, None, None, 5, {OPUS: 5}, 4),
    }

    # Whichever version reaches the archive first, the later one of the other version does not mix with it.
    fake_claude.stats_cache(stats_cache_object({"2026-07-12": (None, None, None, {OPUS: 4, SONNET: 2})},
                                               version=5, tokens_version=5))
    (imports / "stats-cache.backup.json").write_text(json.dumps(stats_cache_object(
        {"2026-07-10": (None, None, None, {SONNET: 900, OPUS: 900})})))
    assert import_stats_cache(store, fake_claude.root, imports) == 1
    assert rows(store)["2026-07-12"] == (None, None, None, 6, {OPUS: 4, SONNET: 2}, 5)
    assert rows(store)["2026-07-10"] == (None, None, None, 300, {SONNET: 300}, 5)
    assert import_stats_cache(store, fake_claude.root, imports) == 0


def test_stats_cache_unknown_version_is_skipped(fake_claude, store, imports):
    day = {"2026-03-06": (28, 1, 9, {SONNET: 3156})}
    path = fake_claude.root / "stats-cache.json"
    no_version = {k: v for k, v in stats_cache_object(day).items() if k != "version"}
    for text in (json.dumps(stats_cache_object(day, version=3)), json.dumps(stats_cache_object(day, version=6)),
                 json.dumps(no_version), "[4]", "not json", ""):
        path.write_text(text)
        assert import_stats_cache(store, fake_claude.root, imports) == 0
    assert rows(store) == {}
    assert store.coverage() == {"stats_cache": (None, None)}


def test_stats_cache_backup_fills_days_missing_in_live_file(fake_claude, store, imports):
    fake_claude.stats_cache(stats_cache_object({
        "2026-11-20": (10, 1, 4, {OPUS: 900}),
        "2026-07-10": (200, 2, 30, {SONNET: 9000}),  # also in the backup, with cache tokens counted
    }, version=5, tokens_version=5))
    backup = {
        "2026-03-06": (28, 1, 9, {SONNET: 3156}),
        "2026-07-10": (184, 1, 21, {SONNET: 5000}),
        "2026-07-11": (None, None, None, {SONNET: 40}),  # tokens without activity
        "2026-07-12": (3, 1, 0, None),  # activity without tokens
    }
    (imports / "stats-cache.backup-2026-12-02.json").write_text(json.dumps(stats_cache_object(backup)))
    other = stats_cache_object({"2020-01-01": (1, 1, 1, {SONNET: 1})})
    (imports / "notes.json").write_text(json.dumps(other))  # not a copy

    assert import_stats_cache(store, fake_claude.root, imports) == 5
    assert rows(store) == {
        "2026-03-06": (28, 1, 9, 3156, {SONNET: 3156}, 4),
        "2026-07-10": (200, 2, 30, 9000, {SONNET: 9000}, 5),
        "2026-07-11": (None, None, None, 40, {SONNET: 40}, 4),
        "2026-07-12": (3, 1, 0, None, None, None),
        "2026-11-20": (10, 1, 4, 900, {OPUS: 900}, 5),
    }
    assert import_stats_cache(store, fake_claude.root, imports) == 0
    assert store.coverage() == {"stats_cache": (datetime(2026, 3, 6, 12, tzinfo=UTC).timestamp(),
                                                datetime(2026, 11, 20, 12, tzinfo=UTC).timestamp())}


def test_stats_cache_ignores_malformed_days_and_values(fake_claude, store, imports):
    obj = stats_cache_object({"2026-03-06": (28, 1, 9, {SONNET: 3156})})
    obj["dailyActivity"] += [
        {"date": "2026-13-45", "messageCount": 1}, {"date": "20260307", "messageCount": 1}, {"date": 5},
        "x", {"messageCount": 1}, {"date": "2026-03-08", "messageCount": True, "sessionCount": -1,
                                   "toolCallCount": "7"},
    ]
    obj["dailyModelTokens"] += [
        {"date": "2026-03-09", "tokensByModel": [1]},
        {"date": "2026-03-10", "tokensByModel": {SONNET: "5", OPUS: -3, "": 4, "claude-x": 6}},
        # No valid count at all: no number is known for these days, so they are not stored (not even as zero).
        {"date": "2026-03-11", "tokensByModel": {}},
        {"date": "2026-03-12", "tokensByModel": {SONNET: "5", OPUS: True, "": 4}},
    ]
    fake_claude.stats_cache(obj)

    assert import_stats_cache(store, fake_claude.root, imports) == 2
    assert rows(store) == {
        "2026-03-06": (28, 1, 9, 3156, {SONNET: 3156}, 4),
        "2026-03-10": (None, None, None, 6, {"claude-x": 6}, 4),
    }
    assert store.coverage() == {"stats_cache": (datetime(2026, 3, 6, 12, tzinfo=UTC).timestamp(),
                                                datetime(2026, 3, 10, 12, tzinfo=UTC).timestamp())}


def test_stats_cache_without_files_imports_nothing(tmp_path, store):
    assert import_stats_cache(store, tmp_path / "no-claude", tmp_path / "no-imports") == 0
    assert store.coverage() == {"stats_cache": (None, None)}
