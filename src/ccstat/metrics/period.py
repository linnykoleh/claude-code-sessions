"""Periods of local days: what --period, --since and --until select, the previous period of equal length, and the
time zone days are counted in.

A period is whole local days, [midnight of its first day, midnight after its last day), so a day that loses or gains
an hour to a clock change is 23 or 25 hours long. Days after today hold no data yet, so a period never ends after
today. Labels are English whatever the locale. A time that no date can be made of (an archive's broken value)
counts as no data wherever a day is taken from a stored time (safe_local_day)."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_PERIOD = "30d"
LOCALTIME = Path("/etc/localtime")  # a link to the system's zone file (or a copy of it)
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_LAST_DAYS = re.compile(r"([1-9][0-9]{0,4})d")
_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DAY = timedelta(days=1)


@dataclass(frozen=True)
class Period:
    start: datetime  # local midnight of the first day, aware
    end: datetime  # local midnight after the last day, aware: the period is [start, end)
    tz: tzinfo
    label: str  # e.g. 'last 30 days (Nov 3 – Dec 2)'

    def days(self) -> list[date]:
        first = self.start.date()
        return [first + timedelta(days=n) for n in range(self.n_days)]

    @property
    def n_days(self) -> int:
        return (self.end.date() - self.start.date()).days

    def previous(self) -> Period:
        """The same number of days just before this period, for trends."""
        n = self.n_days
        last = self.start.date() - _DAY
        first = last - timedelta(days=n - 1)
        reference_year = (self.end.date() - _DAY).year
        return _span(first, last, self.tz, f"previous {_days(n)} ({_range(first, last, reference_year)})")

    def contains(self, ts: float) -> bool:
        return self.start.timestamp() <= ts < self.end.timestamp()


def day_start(day: date, tz: tzinfo) -> datetime:
    """Local midnight at the start of `day`. Where a clock change skips midnight, the first moment of the day."""
    return datetime.combine(day, time(), tzinfo=tz)


def local_day(ts: float, tz: tzinfo) -> date:
    return datetime.fromtimestamp(ts, tz).date()


def safe_local_day(ts: float | None, tz: tzinfo) -> date | None:
    """The local day of a stored time; None when there is none or when no date can be made of it (NaN, or out of
    range), so a broken value reads as no data instead of failing."""
    if ts is None:
        return None
    try:
        return local_day(ts, tz)
    except (OverflowError, OSError, ValueError):
        return None


def parse_period(*, period: str | None, since: str | None, until: str | None, now: datetime, tz: tzinfo,
                 data_start: float | None, default: str = DEFAULT_PERIOD) -> Period:
    """The period the flags select. 'Nd' (7d, 30d, 90d…) is the last N local days with today, 'ytd' starts on
    New Year's Day and 'all' on the day of `data_start` (today when there is no data yet, or no date can be made of
    it). --since and --until are inclusive dates: --since runs through today, --until ends the named period on that
    day. `now` is aware."""
    today = now.astimezone(tz).date()
    first = _flag_date("--since", since)
    last = _flag_date("--until", until)
    if first is not None and last is not None and first > last:
        raise ValueError(f"--since {since} is after --until {until}")
    if first is not None and first > today:
        raise ValueError(f"--since {since} is after today")
    last = today if last is None else min(last, today)
    if first is not None:
        return _span(first, last, tz, _range(first, last, today.year))

    name = period or default
    key = name.strip().lower()
    if key == "ytd":
        first, title = date(last.year, 1, 1), "year to date"
    elif key == "all":
        start = safe_local_day(data_start, tz)
        first = last if start is None else min(start, last)
        title = "all time"
    elif match := _LAST_DAYS.fullmatch(key):
        n = int(match.group(1))
        first, title = last - timedelta(days=n - 1), f"last {_days(n)}"
    else:
        raise ValueError(f"unknown period {name!r}: use 7d, 30d, 90d, ytd or all")
    span = _range(first, last, today.year)
    return _span(first, last, tz, span if until is not None else f"{title} ({span})")


def resolve_tz(name: str | None, *, env: Mapping[str, str] = os.environ, localtime: Path = LOCALTIME) -> tzinfo:
    """The zone --tz names, else the system's zone with its daylight-saving rules: $TZ, else the zone that
    /etc/localtime links to or holds. A fixed offset (today's) is the last resort, for a system whose zone cannot
    be found."""
    if name is not None:
        zone = _zone(name.strip())
        if zone is None:
            raise ValueError(f"unknown time zone {name!r}")
        return zone
    configured = env.get("TZ", "").strip().removeprefix(":")
    zone = (_zone(configured) if configured else None) or _localtime_zone(localtime)
    return zone or datetime.now().astimezone().tzinfo or UTC


def _zone(text: str) -> tzinfo | None:
    """A zone from its key ('Europe/Kyiv') or from the path of its file ('/usr/share/zoneinfo/Europe/Kyiv')."""
    if not text.startswith("/"):
        return _zone_by_key(text)
    _, found, key = text.rpartition("zoneinfo/")
    return (_zone_by_key(key) if found else None) or _zone_from_file(Path(text))


def _localtime_zone(path: Path) -> tzinfo | None:
    try:
        target = os.readlink(path)
    except OSError:  # not a link: a copy of the zone file, or nothing
        return _zone_from_file(path)
    _, found, key = target.rpartition("zoneinfo/")
    return (_zone_by_key(key) if found else None) or _zone_from_file(path)


def _zone_by_key(key: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, OSError):  # unknown, malformed, or a folder such as 'Europe'
        return None


def _zone_from_file(path: Path) -> ZoneInfo | None:
    try:
        with path.open("rb") as file:
            return ZoneInfo.from_file(file)
    except (OSError, ValueError):
        return None


def _flag_date(flag: str, text: str | None) -> date | None:
    if text is None:
        return None
    value = text.strip()
    try:
        if _ISO_DAY.fullmatch(value):
            return date.fromisoformat(value)
    except ValueError:  # 2026-02-30
        pass
    raise ValueError(f"{flag} needs a date as YYYY-MM-DD, got {text!r}")


def _span(first: date, last: date, tz: tzinfo, label: str) -> Period:
    return Period(start=day_start(first, tz), end=day_start(last + _DAY, tz), tz=tz, label=label)


def _days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def _range(first: date, last: date, year: int) -> str:
    """'Nov 3 – Dec 2'; with years when the days are not both in `year`: 'Dec 20, 2025 – Jan 5, 2026'. One day
    is shown once."""
    with_year = not first.year == last.year == year
    if first == last:
        return _day(first, with_year)
    return f"{_day(first, with_year)} – {_day(last, with_year)}"


def _day(day: date, with_year: bool) -> str:
    text = f"{MONTHS[day.month - 1]} {day.day}"
    return f"{text}, {day.year}" if with_year else text
