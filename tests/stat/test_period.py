"""Periods of local days: the last N days with today, --since and --until, the previous period of equal length,
the system time zone with its DST rules, and day boundaries on the day Kyiv moves its clocks."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import TZPATH, ZoneInfo

import pytest

from ccs.stat.ingest.store import Store
from ccs.stat.ingest.sync import sync
from ccs.stat.metrics.aggregate import daily_metric
from ccs.stat.metrics.dataset import Dataset
from ccs.stat.metrics.period import local_day, parse_period, resolve_tz
from ccs.stat.pricing import PriceTable

KYIV = ZoneInfo("Europe/Kyiv")
NOW = datetime(2026, 12, 2, 15, 30, tzinfo=UTC)  # 17:30 in Kyiv


def parsed(**flags):
    args = {"period": None, "since": None, "until": None, "now": NOW, "tz": KYIV, "data_start": None}
    return parse_period(**{**args, **flags})


def test_period_last_30_days_includes_today_and_29_previous_days():
    p = parsed(period="30d")

    assert p.n_days == 30
    assert p.days() == [date(2026, 11, 3) + timedelta(days=i) for i in range(30)]
    assert (p.start, p.end) == (datetime(2026, 11, 3, tzinfo=KYIV), datetime(2026, 12, 3, tzinfo=KYIV))
    assert p.label == "last 30 days (Nov 3 – Dec 2)"
    assert p.contains(datetime(2026, 11, 2, 22, 0, tzinfo=UTC).timestamp())  # midnight of Nov 3 in Kyiv
    assert not p.contains(datetime(2026, 11, 2, 21, 59, 59, tzinfo=UTC).timestamp())
    assert p.contains(datetime(2026, 12, 2, 23, 59, 59, tzinfo=KYIV).timestamp())
    assert not p.contains(datetime(2026, 12, 3, tzinfo=KYIV).timestamp())

    assert parsed() == p  # 30d is the default
    assert parsed(default="7d").label == "last 7 days (Nov 26 – Dec 2)"
    late = datetime(2026, 12, 2, 23, 30, tzinfo=UTC)  # already Dec 3 in Kyiv
    assert parsed(now=late).days()[-1] == date(2026, 12, 3)
    assert parsed(now=late, tz=UTC).days()[-1] == date(2026, 12, 2)


def test_period_previous_has_same_length():
    week = parsed(period="7d")
    before = week.previous()
    assert before.days() == [date(2026, 11, 19) + timedelta(days=i) for i in range(7)]
    assert before.end == week.start
    assert before.label == "previous 7 days (Nov 19 – Nov 25)"

    month = parsed(period="30d").previous()  # Oct 4 – Nov 2, across the night Kyiv moves its clocks back
    assert (month.n_days, month.days()[0], month.days()[-1]) == (30, date(2026, 10, 4), date(2026, 11, 2))
    assert month.end.timestamp() - month.start.timestamp() == 30 * 86400 + 3600
    assert month.previous().days()[-1] == date(2026, 10, 3)

    span = parsed(since="2026-11-01", until="2026-11-15").previous()
    assert (span.n_days, span.days()[0], span.days()[-1]) == (15, date(2026, 10, 17), date(2026, 10, 31))
    assert span.label == "previous 15 days (Oct 17 – Oct 31)"
    assert parsed(since="2026-01-03", until="2026-01-03").previous().label == "previous 1 day (Jan 2)"
    new_year = parsed(since="2026-01-01", until="2026-01-02").previous()  # years show outside the period's year
    assert new_year.label == "previous 2 days (Dec 30, 2025 – Dec 31, 2025)"


def test_since_until_are_inclusive_local_dates():
    p = parsed(since="2026-11-01", until="2026-11-15")

    assert (p.n_days, p.days()[0], p.days()[-1]) == (15, date(2026, 11, 1), date(2026, 11, 15))
    assert p.label == "Nov 1 – Nov 15"
    assert p.contains(datetime(2026, 10, 31, 22, 0, tzinfo=UTC).timestamp())  # midnight of Nov 1 in Kyiv
    assert not p.contains(datetime(2026, 10, 31, 21, 59, tzinfo=UTC).timestamp())
    assert p.contains(datetime(2026, 11, 15, 23, 59, 59, tzinfo=KYIV).timestamp())
    assert not p.contains(datetime(2026, 11, 16, tzinfo=KYIV).timestamp())

    # Only --until: the period's length, ending on that day. Only --since: through today.
    assert parsed(until="2026-11-15").days()[0] == date(2026, 10, 17)
    assert parsed(period="7d", until="2026-11-15").label == "Nov 9 – Nov 15"
    assert parsed(since="2026-11-20").label == "Nov 20 – Dec 2"
    # Days after today hold no data yet, so the period stops at today.
    assert parsed(since="2026-11-20", until="2027-01-31").days()[-1] == date(2026, 12, 2)
    assert parsed(since="2025-12-20", until="2026-01-05").label == "Dec 20, 2025 – Jan 5, 2026"
    assert parsed(since="2025-03-01", until="2025-03-31").label == "Mar 1, 2025 – Mar 31, 2025"

    with pytest.raises(ValueError, match="--since 2026-11-20 is after --until 2026-11-10"):
        parsed(since="2026-11-20", until="2026-11-10")
    with pytest.raises(ValueError, match="--since 2026-12-10 is after today"):
        parsed(since="2026-12-10")
    with pytest.raises(ValueError, match="--until needs a date as YYYY-MM-DD"):
        parsed(until="15.11.2026")


def test_ytd_and_all_start_on_new_year_and_on_the_first_day_of_data():
    assert parsed(period="ytd").label == "year to date (Jan 1 – Dec 2)"
    first = datetime(2026, 10, 21, 22, 30, tzinfo=UTC).timestamp()  # 00:30 on Oct 22 in Kyiv
    everything = parsed(period="all", data_start=first)
    assert (everything.days()[0], everything.label) == (date(2026, 10, 22), "all time (Oct 22 – Dec 2)")
    alone = parsed(period="all")  # no data yet: today alone
    assert (alone.days(), alone.label) == ([date(2026, 12, 2)], "all time (Dec 2)")
    assert parsed(period="all", data_start=first, until="2026-10-01").days() == [date(2026, 10, 1)]
    for broken in (1e300, -1e300, float("nan")):  # a time no date can be made of counts as no data, as in Dataset
        assert parsed(period="all", data_start=broken) == alone
    assert parsed(period="ytd", until="2025-02-10").label == "Jan 1, 2025 – Feb 10, 2025"
    assert parsed(period="14d").n_days == 14
    assert parsed(period="1d").label == "last 1 day (Dec 2)"
    assert parsed(period=" YTD ") == parsed(period="ytd")

    with pytest.raises(ValueError, match="unknown period 'month': use 7d, 30d, 90d, ytd or all"):
        parsed(period="month")
    with pytest.raises(ValueError, match="unknown period '0d'"):
        parsed(period="0d")


def test_system_zone_keeps_dst_rules_from_tz_or_the_localtime_link(tmp_path):
    assert resolve_tz("Europe/Kyiv") is KYIV
    with pytest.raises(ValueError, match="unknown time zone 'Mars/Olympus'"):
        resolve_tz("Mars/Olympus")

    missing = tmp_path / "missing"
    assert resolve_tz(None, env={"TZ": ":Europe/Kyiv"}, localtime=missing) is KYIV
    assert resolve_tz(None, env={"TZ": "/usr/share/zoneinfo/Europe/Kyiv"}, localtime=missing) is KYIV

    link = tmp_path / "localtime"
    link.symlink_to("/var/db/timezone/zoneinfo/America/New_York")  # macOS layout; only the link's text is read
    assert resolve_tz(None, env={}, localtime=link) is ZoneInfo("America/New_York")
    assert resolve_tz(None, env={"TZ": "Europe/Kyiv"}, localtime=link) is KYIV  # $TZ wins, as it does for libc
    assert resolve_tz(None, env={"TZ": "Not/AZone"}, localtime=link) is ZoneInfo("America/New_York")

    assert isinstance(resolve_tz(None, env={}, localtime=missing), timezone)  # the last resort: a fixed offset


def test_system_zone_read_from_a_copied_zone_file_keeps_dst_rules(tmp_path):
    # Some systems copy the zone file to /etc/localtime instead of linking it. This needs the system's tzdata,
    # which a Python with only the tzdata package does not have.
    source = next((Path(folder) / "Europe" / "Kyiv" for folder in TZPATH
                   if (Path(folder) / "Europe" / "Kyiv").is_file()), None)
    if source is None:
        pytest.skip("no system zone files in zoneinfo.TZPATH")
    copied = tmp_path / "copied"
    copied.write_bytes(source.read_bytes())

    zone = resolve_tz(None, env={}, localtime=copied)

    assert datetime(2026, 1, 15, tzinfo=zone).utcoffset() == timedelta(hours=2)
    assert datetime(2026, 7, 15, tzinfo=zone).utcoffset() == timedelta(hours=3)


def test_day_buckets_follow_dst_transition_in_kyiv(fake_claude, tmp_path):
    # Kyiv moves its clocks back from 04:00 to 03:00 on 2026-10-25, so that day lasts 25 hours,
    # and forward from 03:00 to 04:00 on 2026-03-29, so that day lasts 23 hours.
    p = parsed(since="2026-10-24", until="2026-10-26")
    assert p.end.timestamp() - p.start.timestamp() == 3 * 86400 + 3600
    spring = parsed(since="2026-03-29", until="2026-03-29")
    assert spring.end.timestamp() - spring.start.timestamp() == 23 * 3600

    moments = [
        datetime(2026, 10, 24, 8, 0, tzinfo=UTC),  # 11:00 EEST on Oct 24
        datetime(2026, 10, 24, 21, 30, tzinfo=UTC),  # 00:30 EEST on Oct 25
        datetime(2026, 10, 25, 21, 30, tzinfo=UTC),  # 23:30 EET on Oct 25; a fixed +03:00 would say Oct 26
        datetime(2026, 10, 25, 22, 30, tzinfo=UTC),  # 00:30 EET on Oct 26
    ]
    expected = [date(2026, 10, 24), date(2026, 10, 25), date(2026, 10, 25), date(2026, 10, 26)]
    assert [local_day(moment.timestamp(), KYIV) for moment in moments] == expected

    session = fake_claude.session()
    for moment in moments:
        session.prompt(moment)
        session.assistant(moment + timedelta(seconds=5), output=10)
    store = Store.open(tmp_path / "archive.db")
    try:
        sync(store, fake_claude.root)
        ds = Dataset.load(store, p, PriceTable.load())

        assert [m.day for m in ds.msgs] == expected
        assert [prompt.day for prompt in ds.prompts] == expected
        assert daily_metric(ds, "prompts") == {date(2026, 10, 24): 1.0, date(2026, 10, 25): 2.0,
                                               date(2026, 10, 26): 1.0}
    finally:
        store.close()
