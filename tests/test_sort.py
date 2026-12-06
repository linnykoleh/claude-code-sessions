"""Sorting the list: a click on a column title sorts by it, a second click the other way."""

from ccs import cli
from ccs.cli import Sort, clicked, sort_sessions
from ccs.sessions import Session

PRICES = {"claude-opus-5-5": {"input": 1.0, "output": 0.0, "cache_write": 0.0, "cache_write_1h": 0.0,
                              "cache_read": 0.0}}  # a dollar per input token; no "context": a 200K window


def session(sid, project="api", last=0.0, span=60.0, dollars=0.0, context=0, model="claude-opus-5-5"):
    s = Session(id=sid, file=f"/p/{sid}.jsonl", cwd=f"/code/{project}", title=sid, first_ts=1e9 + last - span,
                last_ts=1e9 + last, context=context, model=model)
    if dollars:
        s.usage.add(model, {"input_tokens": dollars})
    return s


def ids(sessions):
    return [s.id for s in sessions]


def test_the_list_opens_newest_first_and_a_first_click_picks_the_usual_order():
    assert Sort() == Sort("LAST ACTIVITY", True)
    assert clicked(Sort(), "PROJECT") == Sort("PROJECT", False)
    assert [clicked(Sort(), t) for t in ("COST", "TIME", "CTX")] == [Sort("COST", True), Sort("TIME", True),
                                                                     Sort("CTX", True)]
    assert clicked(Sort("PROJECT", False), "LAST ACTIVITY") == Sort()


def test_a_second_click_turns_the_order_around_whatever_fzf_hands_over_around_the_title():
    assert clicked(Sort(), "LAST ACTIVITY ▼") == Sort("LAST ACTIVITY", False)
    assert clicked(Sort("PROJECT", False), "PROJECT ▲") == Sort("PROJECT", True)
    assert clicked(Sort("TIME", True), "  TIME ▼\t") == Sort("TIME", False)
    assert clicked(Sort(), "PROJECT △") == Sort("PROJECT", False)
    assert clicked(Sort(), "  COST ▽") == Sort("COST", True)


def test_a_click_anywhere_but_a_sortable_title_sorts_nothing():
    for word in ("TITLE", "", " ", "SESSIONS  PROJECTS  COST  CLAUDE TIME", "◐ 1 working · ○ 2 waiting", "COSTS"):
        assert clicked(Sort(), word) is None, word


def test_project_keeps_each_projects_sessions_together_newest_first_both_ways():
    ss = [session("a1", "ai-hub", last=5), session("w1", "worklog", last=4), session("A1", "AICI", last=3),
          session("a2", "ai-hub", last=2), session("b1", "ads-preparator", last=1)]
    assert ids(sort_sessions(ss, PRICES, Sort("PROJECT", False))) == ["b1", "a1", "a2", "A1", "w1"]  # case ignored
    assert ids(sort_sessions(ss, PRICES, Sort("PROJECT", True))) == ["w1", "A1", "a1", "a2", "b1"]


def test_last_activity_sorts_newest_or_oldest_first():
    ss = [session("mid", last=2), session("new", last=3), session("old", last=1)]
    assert ids(sort_sessions(ss, PRICES, Sort())) == ["new", "mid", "old"]
    assert ids(sort_sessions(ss, PRICES, Sort("LAST ACTIVITY", False))) == ["old", "mid", "new"]


def test_cost_time_and_ctx_sort_by_value_equal_ones_newest_first_unknown_ones_last():
    cost = [session("x", last=1, dollars=5), session("y", last=2, dollars=9), session("z", last=3, dollars=5),
            session("u", last=4, dollars=1, model="mystery")]  # no price: COST shows —
    assert ids(sort_sessions(cost, PRICES, Sort("COST", True))) == ["y", "z", "x", "u"]
    assert ids(sort_sessions(cost, PRICES, Sort("COST", False))) == ["z", "x", "y", "u"]
    time = [session("x", last=1, span=3600), session("y", last=2, span=60), session("z", last=3, span=3600)]
    assert ids(sort_sessions(time, PRICES, Sort("TIME", True))) == ["z", "x", "y"]
    assert ids(sort_sessions(time, PRICES, Sort("TIME", False))) == ["y", "z", "x"]
    ctx = [session("x", last=1, context=100_000), session("y", last=2), session("z", last=3, context=180_000)]
    assert ids(sort_sessions(ctx, PRICES, Sort("CTX", True))) == ["z", "x", "y"]  # y: no answer yet, no CTX
    assert ids(sort_sessions(ctx, PRICES, Sort("CTX", False))) == ["x", "z", "y"]


def test_every_sortable_title_has_a_triangle_and_the_sorted_one_is_solid():
    def titles(sort):
        return [f.strip() for f in cli.header_row(cli.Columns(), sort).split("\t")]
    # hollow: which way a first click sorts; solid: the column the list is sorted by, and which way
    assert titles(Sort()) == ["", "LAST ACTIVITY ▼", "PROJECT △", "COST ▽", "TIME ▽", "CTX ▽"]
    assert titles(Sort("PROJECT", False)) == ["", "LAST ACTIVITY ▽", "PROJECT ▲", "COST ▽", "TIME ▽", "CTX ▽"]
    assert titles(Sort("PROJECT", True))[2] == "PROJECT ▼"
    assert titles(Sort("CTX", False)) == ["", "LAST ACTIVITY ▽", "PROJECT △", "COST ▽", "TIME ▽", "CTX ▲"]
    assert not set("▲▼△▽") & set(cli.header_row())  # --list and an older fzf: no triangles


def test_titles_stay_over_their_columns_with_the_solid_triangle_anywhere():
    s = session("x", project="claude-code-sessions", dollars=1234.56)
    cols = cli.columns([s], PRICES)
    line = cli.row(s, PRICES, {}, cols).split("\t")
    for column in cli.SORTABLE:
        for descending in (True, False):
            header = cli.header_row(cols, Sort(column, descending)).split("\t")
            assert [len(f) for f in header] == [len(f) for f in line], (column, descending)


def test_cost_time_and_ctx_values_stand_four_cells_apart():
    """Values of three characters, as most times and context shares are, stand four cells apart, as the date stands
    from PROJECT (the user's spacing, 2026-12-06); the titles, a triangle wider, stand one and two cells apart."""
    s = session("x", project="claude-code-sessions", span=21 * 60, dollars=5.72, context=50_000)  # 25% of 200K
    cols = cli.columns([s], PRICES)
    assert cli.row(s, PRICES, {}, cols).expandtabs(1).endswith("$5.72    21m    25%")
    assert "COST ▽ TIME ▽  CTX ▽" in cli.header_row(cols, Sort()).expandtabs(1)
