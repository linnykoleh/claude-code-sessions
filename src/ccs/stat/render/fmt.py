"""Number formats for the screens: dollars, token counts, whole numbers, counts of things, the values of a daily
metric, shares, durations, changes and days. A missing value prints as '—' ('n/a' for shares and changes), never
as zero. Month names are English whatever the locale."""

from __future__ import annotations

import math
from datetime import date

DASH = "—"
NA = "n/a"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
UNITS = (("K", 1e3), ("M", 1e6), ("B", 1e9), ("T", 1e12))


def _missing(x: float | None) -> bool:
    return x is None or not math.isfinite(x)


def fmt_usd(x: float | None, *, partial: bool = False, whole: bool = False) -> str:
    """'$2,841' from $100 up, '$12.40' and '$0.03' below. partial=True means a lower bound (a model without a
    price was used), shown as '$2,841+'. whole=True, for an axis, writes a whole number of dollars without its
    cents: '$12' rather than '$12.00', and still '$12.50'."""
    if _missing(x):
        return DASH
    cents = round(abs(x), 2)
    body = f"{cents:,.0f}" if cents >= 100 or (whole and cents == int(cents)) else f"{cents:.2f}"
    sign = "-" if x < 0 and cents else ""
    return f"{sign}${body}{'+' if partial else ''}"


def fmt_tokens(n: int | float | None) -> str:
    """'950', '18.2K', '412K', '6.6B': one decimal below 100 of a unit, none from 100 up."""
    if _missing(n):
        return DASH
    sign = "-" if n < 0 else ""
    value = abs(n)
    if round(value) < 1000:
        return f"{sign}{round(value)}"
    for unit, size in UNITS:
        scaled = value / size
        text = f"{scaled:.1f}" if scaled < 99.95 else f"{scaled:.0f}"
        if float(text) < 1000:  # 999.96K is shown as 1.0M, not 1000K
            return f"{sign}{text}{unit}"
    return f"{sign}{value / UNITS[-1][1]:,.0f}{UNITS[-1][0]}"


def fmt_int(n: int | float | None) -> str:
    """'1,034'."""
    if _missing(n):
        return DASH
    return f"{round(n):,}"


def fmt_count(n: int, word: str) -> str:
    """'1 file', '2 files', '1,034 prompts': a count and its word, plural but for one."""
    return f"{fmt_int(n)} {word}{'' if n == 1 else 's'}"


def fmt_metric(metric: str, value: float | None, *, partial: bool = False, whole: bool = False) -> str:
    """A value of a daily metric (metrics.aggregate.METRICS), as every screen and calendar legend prints it: '84'
    prompts or sessions, '$12.40' of cost, '6.6M' tokens or lines changed, '1h30' active hours. `partial` and
    `whole` go to fmt_usd: a lower bound ('$12.40+'), and a whole number of dollars without cents ('$12')."""
    if metric == "cost":
        return fmt_usd(value, partial=partial, whole=whole)
    if metric == "hours":
        return fmt_duration(None if value is None else value * 3600)
    return fmt_tokens(value) if metric in ("tokens", "lines") else fmt_int(value)


def fmt_pct(x: float | None, digits: int = 0) -> str:
    """A share from 0 to 1 as a percentage: 0.71 → '71%'; no share is 'n/a'."""
    if _missing(x):
        return NA
    return f"{x * 100:.{digits}f}%"


def fmt_share(x: float | None) -> str:
    """A part's share of a whole, as fmt_pct writes it, but '<1%' for a share above zero that rounds to nothing:
    0.61 → '61%', 0.004 → '<1%', 0 → '0%'; no share is 'n/a'."""
    text = fmt_pct(x)
    return "<1%" if text == "0%" and x else text


def fmt_duration(seconds: float | None) -> str:
    """'3h12', '45m', '30s'. Minutes are whole minutes passed: 3 h 12 min 45 s is '3h12'."""
    if _missing(seconds):
        return DASH
    total = max(0, round(seconds))
    if total < 60:
        return f"{total}s"
    minutes = total // 60
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}"


def fmt_delta(pct: float | None) -> str:
    """A change against the previous period, in percent points: 18.0 → '▲ 18%', -3.0 → '▼ 3%'; less than half a
    point is '0%'; no comparable previous period is 'n/a'."""
    if _missing(pct):
        return NA
    whole = math.floor(abs(pct) + 0.5)
    if whole == 0:
        return "0%"
    return f"{'▲' if pct > 0 else '▼'} {whole:,}%"


def fmt_day(d: date) -> str:
    """'Nov 21'."""
    return f"{MONTHS[d.month - 1]} {d.day}"
