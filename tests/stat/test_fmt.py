"""Number, money, duration and date formats used on every screen."""

from __future__ import annotations

import math
from datetime import date

import pytest

from ccs.stat.render.fmt import (
    fmt_count,
    fmt_day,
    fmt_delta,
    fmt_duration,
    fmt_int,
    fmt_metric,
    fmt_pct,
    fmt_share,
    fmt_tokens,
    fmt_usd,
)

CASES = [
    # dollars: whole from $100 up, cents below; a lower bound gets '+'; no value is a dash
    (fmt_usd, (2841.0,), {}, "$2,841"),
    (fmt_usd, (12.4,), {}, "$12.40"),
    (fmt_usd, (0.03,), {}, "$0.03"),
    (fmt_usd, (0,), {}, "$0.00"),
    (fmt_usd, (2841.0,), {"partial": True}, "$2,841+"),
    (fmt_usd, (12.4,), {"partial": True}, "$12.40+"),
    (fmt_usd, (99.996,), {}, "$100"),
    (fmt_usd, (1_234_567.8,), {}, "$1,234,568"),
    (fmt_usd, (None,), {}, "—"),
    (fmt_usd, (None,), {"partial": True}, "—"),
    (fmt_usd, (math.nan,), {}, "—"),
    # whole=True, for an axis: a whole number of dollars without its '.00'
    (fmt_usd, (12.0,), {"whole": True}, "$12"),
    (fmt_usd, (0,), {"whole": True}, "$0"),
    (fmt_usd, (0.001,), {"whole": True}, "$0"),
    (fmt_usd, (12.5,), {"whole": True}, "$12.50"),
    (fmt_usd, (12.0,), {"whole": True, "partial": True}, "$12+"),
    (fmt_usd, (-4.0,), {"whole": True}, "-$4"),
    (fmt_usd, (None,), {"whole": True}, "—"),
    # a count and its word, plural but for one
    (fmt_count, (1, "file"), {}, "1 file"),
    (fmt_count, (0, "commit"), {}, "0 commits"),
    (fmt_count, (1034, "prompt"), {}, "1,034 prompts"),
    (fmt_count, (9, "limit hit"), {}, "9 limit hits"),
    # a value of a daily metric, as a calendar's legend shows it
    (fmt_metric, ("prompts", 84.0), {}, "84"),
    (fmt_metric, ("sessions", 1_034), {}, "1,034"),
    (fmt_metric, ("cost", 12.0), {}, "$12.00"),
    (fmt_metric, ("cost", 12.0), {"whole": True}, "$12"),
    (fmt_metric, ("cost", 12.4), {"partial": True}, "$12.40+"),
    (fmt_metric, ("tokens", 6_600_000), {}, "6.6M"),
    (fmt_metric, ("lines", 1_234), {}, "1.2K"),
    (fmt_metric, ("hours", 1.5), {}, "1h30"),
    (fmt_metric, ("hours", None), {}, "—"),
    (fmt_metric, ("prompts", None), {}, "—"),
    # tokens: one decimal below 100 of a unit, none above; the unit rolls over instead of showing 1000K
    (fmt_tokens, (6_600_000_000,), {}, "6.6B"),
    (fmt_tokens, (412_000,), {}, "412K"),
    (fmt_tokens, (950,), {}, "950"),
    (fmt_tokens, (0,), {}, "0"),
    (fmt_tokens, (18_234,), {}, "18.2K"),
    (fmt_tokens, (99_960,), {}, "100K"),
    (fmt_tokens, (999_960,), {}, "1.0M"),
    (fmt_tokens, (1_920_000_000,), {}, "1.9B"),
    (fmt_tokens, (None,), {}, "—"),
    # whole numbers
    (fmt_int, (1034,), {}, "1,034"),
    (fmt_int, (0,), {}, "0"),
    (fmt_int, (1_234_567,), {}, "1,234,567"),
    (fmt_int, (None,), {}, "—"),
    # shares 0..1 as percent
    (fmt_pct, (0.71,), {}, "71%"),
    (fmt_pct, (0.0,), {}, "0%"),
    (fmt_pct, (1.0,), {}, "100%"),
    (fmt_pct, (0.7123,), {"digits": 1}, "71.2%"),
    (fmt_pct, (None,), {}, "n/a"),
    (fmt_pct, (math.nan,), {}, "n/a"),
    # a part's share of a whole: one above zero never reads as none
    (fmt_share, (0.61,), {}, "61%"),
    (fmt_share, (0.004,), {}, "<1%"),
    (fmt_share, (0.0,), {}, "0%"),
    (fmt_share, (None,), {}, "n/a"),
    # durations: hours and minutes, minutes, seconds
    (fmt_duration, (3 * 3600 + 12 * 60,), {}, "3h12"),
    (fmt_duration, (3 * 3600 + 12 * 60 + 45,), {}, "3h12"),
    (fmt_duration, (3600,), {}, "1h00"),
    (fmt_duration, (26 * 3600,), {}, "26h00"),
    (fmt_duration, (45 * 60,), {}, "45m"),
    (fmt_duration, (30,), {}, "30s"),
    (fmt_duration, (59.6,), {}, "1m"),
    (fmt_duration, (0,), {}, "0s"),
    (fmt_duration, (None,), {}, "—"),
    # change in percent points against the previous period
    (fmt_delta, (18.0,), {}, "▲ 18%"),
    (fmt_delta, (-3.0,), {}, "▼ 3%"),
    (fmt_delta, (2.6,), {}, "▲ 3%"),
    (fmt_delta, (1234.0,), {}, "▲ 1,234%"),
    (fmt_delta, (0.0,), {}, "0%"),
    (fmt_delta, (-0.4,), {}, "0%"),
    (fmt_delta, (None,), {}, "n/a"),
    (fmt_delta, (math.inf,), {}, "n/a"),
    # days
    (fmt_day, (date(2026, 11, 21),), {}, "Nov 21"),
    (fmt_day, (date(2026, 12, 2),), {}, "Dec 2"),
    (fmt_day, (date(2026, 1, 1),), {}, "Jan 1"),
]


@pytest.mark.parametrize(("func", "args", "kwargs", "expected"), CASES,
                         ids=[f"{c[0].__name__}{c[1]}{c[2] or ''}" for c in CASES])
def test_fmt_helpers(func, args, kwargs, expected):
    assert func(*args, **kwargs) == expected
