"""`ccs stat html`: the screens on one page. The page loads nothing (no URL, no script, no style attribute, and a
Content-Security-Policy that admits its one style sheet by its hash), escapes every text that comes from the
archive, shows the numbers of each command's --json, draws a day without data apart from a day of zero, gives every
mark of a chart a tooltip and every chart a table of its numbers, follows the theme palettes in a light and a dark
scheme, and is written where -o says (by default to ccs stat's cache folder), then opened with --open."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from html.parser import HTMLParser
from pathlib import Path

import pytest
from demo.stat.make_demo import make_demo

from builders import FakeClaude
from ccs.stat import paths
from ccs.stat.cli import main
from ccs.stat.record import snapshot_from_statusline, write_snapshot
from ccs.stat.render.fmt import (
    DASH,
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
from ccs.stat.render.table import MINUS
from ccs.stat.render.theme import CATEGORICAL, DARK, LIGHT, STATUS
from ccs.stat.render.widgets import BADGES, WEEKDAYS

NOW = datetime(2026, 12, 2, 23, 30, tzinfo=UTC)  # late enough that the demo's last sessions have ended
CLEARED = ("NO_COLOR", "FORCE_COLOR", "CCSTAT_NOW", "CCSTAT_MUTE", "CCSTAT_DEBUG", "CCSTAT_OFFLINE", "COLORFGBG")
COMMANDS = ("overview", "time", "projects", "sessions", "code", "tools", "context", "habits", "limits")
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
# what may fetch something: elements, and the attributes that hold a URL
FETCHING = {"script", "link", "img", "iframe", "frame", "object", "embed", "applet", "base", "form", "audio", "video",
            "source", "track", "picture", "image", "use", "foreignobject", "portal"}
URL_ATTRIBUTES = {"href", "src", "srcset", "action", "formaction", "poster", "data", "background", "cite", "longdesc",
                  "ping", "manifest", "codebase", "archive", "usemap", "xlink:href", "icon"}
HOSTILE = "<img src=x onerror=alert(1)>"  # a folder name a repository could make


@dataclass
class Mark:
    """A rect or path of an SVG, and where its tooltip comes from."""

    css: str
    titled: bool  # it holds a <title> of its own
    grouped: bool  # it is in a day of a chart, whose group holds the <title>
    swatch: bool  # it is the colour beside a name in a legend, no mark of data


class Page(HTMLParser):
    """A page as the tests read it: every element with its attributes; the text of each element that has an id and
    the rows of each table that has one, the tooltips (SVG <title>) left out of both; the tooltips; the marks of the
    charts; the document's title; and the style sheet as written."""

    def __init__(self, document: str) -> None:
        super().__init__(convert_charrefs=True)
        self.document = document
        self.elements: list[tuple[str, dict[str, str]]] = []
        self.tables: dict[str, list[list[str]]] = {}
        self.tooltips: list[str] = []
        self.marks: list[Mark] = []
        self.title = ""
        self.style = ""
        self._texts: dict[str, list[str]] = {}
        self._open: list[tuple[str, dict[str, str], Mark | None]] = []
        self._svg = 0
        self._tooltip: list[str] | None = None
        self._table: list[str | None] = []
        self._cell: list[str] | None = None
        self.feed(document)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        self.elements.append((tag, attributes))
        if tag in VOID:
            return
        mark = self._mark(tag, attributes)
        table = self._table[-1] if self._table else None
        if tag == "svg":
            self._svg += 1
        elif tag == "title" and self._svg:
            self._tooltip = []
            if self._open and self._open[-1][2] is not None:
                self._open[-1][2].titled = True
        elif tag == "table":
            self._table.append(attributes.get("id"))
            if attributes.get("id"):
                self.tables[attributes["id"]] = []
        elif tag == "tr" and table:
            self.tables[table].append([])
        elif tag in ("td", "th") and table:
            self._cell = []
        self._open.append((tag, attributes, mark))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        self.elements.append((tag, attributes))
        self._mark(tag, attributes)

    def _mark(self, tag: str, attributes: dict[str, str]) -> Mark | None:
        if tag not in ("rect", "path"):
            return None
        within = [(name, element.get("class", "").split()) for name, element, _ in self._open]
        mark = Mark(attributes.get("class", ""), titled=False, grouped=("g", ["day"]) in within,
                    swatch=any(name == "svg" and "swatch" in classes for name, classes in within))
        self.marks.append(mark)
        return mark

    def handle_endtag(self, tag: str) -> None:
        while self._open:
            name, _, _ = self._open.pop()
            if name == tag:
                break
        if tag == "svg":
            self._svg -= 1
        elif tag == "title" and self._tooltip is not None:
            self.tooltips.append("".join(self._tooltip))
            self._tooltip = None
        elif tag in ("td", "th") and self._cell is not None:
            self.tables[self._table[-1]][-1].append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "table":
            self._table.pop()

    def handle_data(self, data: str) -> None:
        if self._tooltip is not None:
            self._tooltip.append(data)
            return
        if self._open and self._open[-1][0] == "title":
            self.title += data
        elif self._open and self._open[-1][0] == "style":
            self.style += data
        for _, attributes, _ in self._open:
            if attributes.get("id"):
                self._texts.setdefault(attributes["id"], []).append(data)
        if self._cell is not None:
            self._cell.append(data)

    def text(self, element_id: str) -> str:
        """The text of the element with this id, its pieces joined by single spaces."""
        assert element_id in self.ids(), f"no element with id {element_id!r}"
        return " ".join(" ".join(self._texts.get(element_id, [])).split())

    def ids(self) -> set[str]:
        return {attributes["id"] for _, attributes in self.elements if attributes.get("id")}

    def rows(self, table_id: str) -> list[dict[str, str]]:
        """The rows of a table, each a dict of its header's cells to its own; a column without a header, which holds
        the bars of the numbers before it, is left out once its cells are found to hold no text."""
        header, *body = self.tables[table_id]
        assert all(cell == "" for row in body for name, cell in zip(header, row, strict=True) if not name)
        return [{name: cell for name, cell in zip(header, row, strict=True) if name} for row in body]

    def classes(self, tag: str) -> list[str]:
        return [attributes.get("class", "") for name, attributes in self.elements if name == tag]


@dataclass(frozen=True)
class Demo:
    page: Page  # `ccs stat html` of the demo
    anonymized: Page  # the same with --anonymize
    filtered: Page  # with --project payments --model opus
    docs: dict[str, dict]  # each command's --json; 'filtered <command>' with the filters
    printed: str  # what `ccs stat html` printed
    path: Path  # the page


def ccstat(*argv: str) -> str:
    """What `ccs stat <argv>` prints in UTC; it must exit with 0 and print nothing on stderr."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main([*argv, "--tz", "UTC", "--color", "never", "--width", "80"])
    assert (code, err.getvalue()) == (0, ""), (argv, err.getvalue())
    return out.getvalue()


def body(document: str) -> dict:
    """A --json document without its schema version."""
    doc = json.loads(document)
    assert doc.pop("schema_version") == 1
    return doc


def snapshots(data: Path) -> None:
    """A month of status-line snapshots to Dec 2, at 10:00 on three days in four: the 5-hour window full on Mondays
    and at 20% and more on the other days, the weekly one rising through each week."""
    for n in range(30):
        day = NOW.date() - timedelta(days=29 - n)
        if n % 4 == 3:
            continue
        at = datetime.combine(day, time(10), UTC)
        five = 100.0 if day.weekday() == 0 else 20.0 + 2 * n
        week_end = datetime.combine(day + timedelta(days=7 - day.weekday()), time(), UTC)
        update = {"session_id": f"demo-{n}", "model": {"id": "claude-opus-5-5"}, "rate_limits": {
            "five_hour": {"used_percentage": five, "resets_at": (at + timedelta(hours=3)).timestamp()},
            "seven_day": {"used_percentage": 10.0 + 12 * day.weekday(), "resets_at": week_end.timestamp()}}}
        snapshot = snapshot_from_statusline(update, at.timestamp())
        assert snapshot is not None and write_snapshot(snapshot, data, min_interval=0)


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> Demo:
    """The demo's data (120 days to Dec 2, 2026, and a month of snapshots) as `ccs stat html` and each command's --json
    show it: built once for the module, in folders of its own."""
    root = tmp_path_factory.mktemp("html-demo")
    make_demo(root / "claude", today=NOW.date())
    snapshots(root / "data")
    with pytest.MonkeyPatch.context() as env:
        for name in CLEARED:
            env.delenv(name, raising=False)
        for name, value in (("CLAUDE_CONFIG_DIR", root / "claude"), ("CCSTAT_DATA_DIR", root / "data"),
                            ("XDG_CACHE_HOME", root / "cache"), ("CCSTAT_NOW", NOW.isoformat())):
            env.setenv(name, str(value))
        path = root / "report.html"
        printed = ccstat("html", "-o", str(path))
        docs = {command: body(ccstat(command, "--json")) for command in COMMANDS}
        filters = ("--project", "payments", "--model", "opus")
        for command in ("overview", "projects", "code"):
            docs[f"filtered {command}"] = body(ccstat(command, "--json", *filters))
        ccstat("html", "-o", str(root / "anonymized.html"), "--anonymize")
        ccstat("html", "-o", str(root / "filtered.html"), *filters)
    return Demo(page=Page(path.read_text(encoding="utf-8")),
                anonymized=Page((root / "anonymized.html").read_text(encoding="utf-8")),
                filtered=Page((root / "filtered.html").read_text(encoding="utf-8")), docs=docs, printed=printed,
                path=path)


@pytest.fixture
def run(monkeypatch, capsys):
    """run(command, *flags) → (exit code, stdout, stderr) of `ccs stat <command>` in UTC at NOW."""
    monkeypatch.setenv("CCSTAT_NOW", NOW.isoformat())

    def go(command: str, *flags: str) -> tuple[int, str, str]:
        code = main([command, "--tz", "UTC", "--color", "never", "--width", "80", *flags])
        out, err = capsys.readouterr()
        return code, out, err

    return go


def at(month: int, day: int, hour: int = 10, minute: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=UTC)


def start(text: str) -> str:
    """A start as the tables write it: 'Dec 1 08:00'."""
    moment = datetime.fromisoformat(text)
    return f"{fmt_day(moment.date())} {moment:%H:%M}"


def badge(status: str) -> str:
    return " ".join(BADGES[status])


def signed(sign: str, n: int | None) -> str:
    return DASH if n is None else f"{sign}{fmt_int(n)}"


def long_day(day: str) -> str:
    """A day as the tooltips write it: 'Wed, Dec 2, 2026'."""
    shown = date.fromisoformat(day)
    return f"{WEEKDAYS[shown.weekday()]}, {fmt_day(shown)}, {shown.year}"


def svg_of(document: str, label: str) -> str:
    """The SVG of the chart that `label` names."""
    found = re.search(rf'<svg [^>]*aria-label="{re.escape(label)}".*?</svg>', document, re.S)
    assert found, label
    return found.group()


def lines_per_day(code: dict) -> list[dict[str, str]]:
    """The rows of the table of lines per day, from `ccs stat code --json`."""
    return [{"Day": day, "+Lines": signed("+", added), f"{MINUS}Lines": signed(MINUS, removed)}
            for day, added, removed in code["daily"]]


# The page loads nothing


def test_html_is_self_contained_without_network_urls(demo):
    page = demo.page

    assert {tag for tag, _ in page.elements}.isdisjoint(FETCHING)
    for tag, attributes in page.elements:
        for name, value in attributes.items():
            assert not name.startswith("on") and name != "style", (tag, name)  # no handler, no style attribute
            if name in URL_ATTRIBUTES:
                assert name == "href" and value.startswith("#") and value[1:] in page.ids(), (tag, name, value)
    assert any(name == "a" for name, _ in page.elements)  # the sections are linked, each within the page
    assert not re.search(r"(?i)https?:|ftp:|javascript:", page.document)  # not even as text
    assert not re.search(r"(?i)url\(|@import|image-set\(", page.style)
    policy = [attributes for tag, attributes in page.elements
              if tag == "meta" and attributes.get("http-equiv", "").lower() == "content-security-policy"]
    digest = base64.b64encode(hashlib.sha256(page.style.encode()).digest()).decode()
    assert [attributes["content"] for attributes in policy] == [
        f"default-src 'none'; style-src 'sha256-{digest}'; base-uri 'none'; form-action 'none'"]
    tags = [tag for tag, _ in page.elements]
    assert tags.index("meta") < tags.index("style") and tags.count("style") == 1  # the policy comes first
    assert page.document.startswith("<!doctype html>")


def test_every_mark_of_a_chart_has_a_tooltip_and_every_chart_a_table(demo):
    page = demo.page
    data = [mark for mark in page.marks if not mark.swatch]

    assert len(data) > 500 and all(mark.titled or mark.grouped for mark in data)
    assert {mark.css for mark in data if mark.grouped} >= {"hit", "bar", "added", "removed", "spark", "spark last"}
    assert page.document.count('<g class="day">') == page.document.count('<g class="day"><title>')
    assert all(tip.strip() for tip in page.tooltips)
    for chart in ("days", "projects-weeks", "calendar", "punch", "code-days", "limits-days"):
        assert page.tables[chart], chart
    assert all(attributes.get("role") == "img" and attributes.get("aria-label")
               for tag, attributes in page.elements if tag == "svg" and "swatch" not in attributes.get("class", ""))


# The numbers


def test_html_numbers_equal_json(demo):
    page, docs = demo.page, demo.docs

    overview = docs["overview"]
    assert f"{page.text('title')} · {page.text('caption')}" == overview["title"]
    assert page.title == overview["title"].rsplit(" · ", 1)[0]
    for kpi in overview["kpis"]:
        trend = kpi["key"] in ("cost", "sessions") and kpi["value"] != DASH
        note = f"{fmt_delta(kpi['delta'])} vs prev" if trend else kpi["line2"]
        assert page.text(f"kpi-{kpi['key']}") == " ".join(part for part in (kpi["title"], kpi["value"], note) if part)
    sparks = {kpi["key"]: kpi["spark"] for kpi in overview["kpis"]}
    assert page.rows("days") == [{
        "Day": row["day"], "Cost": fmt_usd(row["usd"]), "Sessions": fmt_int(sessions), "Tokens": fmt_tokens(tokens),
        "Prompts": fmt_int(prompts)} for row, sessions, tokens, prompts in zip(
            overview["daily_cost"], sparks["sessions"], sparks["tokens"], sparks["active_days"], strict=True)]
    assert page.rows("models") == [{"Model": model["model"], "Share": fmt_share(model["share"])}
                                   for model in overview["models"] if model["share"] > 0]
    assert page.rows("spend") == [{"Kind of token": part["kind"], "Share": fmt_share(part["share"])}
                                  for part in overview["spend_mix"] if part["share"] > 0]

    time_doc = docs["time"]
    assert page.text("time-active-days") == (
        f"Active days {fmt_int(time_doc['active_days'])} of {fmt_int(time_doc['days_with_data'])} days with data")
    assert page.text("time-streak") == (f"Streak {fmt_count(time_doc['current_streak'], 'day')} "
                                        f"longest {fmt_count(time_doc['longest_streak'], 'day')}")
    assert page.text("time-claude-time") == (f"Claude time {fmt_duration(time_doc['claude_time'])} "
                                             f"you {fmt_duration(time_doc['active_time'])} active")
    assert page.rows("calendar") == [{"Day": day, "Prompts": fmt_metric("prompts", value)}
                                     for day, value in time_doc["heatmap"].items()]
    punch = {(cell["weekday"], cell["hour"]): cell["prompts"] for cell in time_doc["punch"]}
    assert page.rows("punch") == [{"Weekday": name, **{str(hour): fmt_int(punch[weekday, hour]) for hour in range(24)}}
                                  for weekday, name in enumerate(WEEKDAYS)]

    assert page.rows("projects-table") == [{
        "Project": row["label"], "Cost": fmt_usd(row["cost"]["usd"], partial=row["cost"]["partial"]),
        "Share": fmt_pct(row["share"]), "Sessions": fmt_int(row["sessions"]),
        "$/sess": fmt_usd(row["cost_per_session"], partial=row["cost"]["partial"]),
        "Ctx p90": fmt_pct(row["ctx_p90"]) + (" !" if (row["ctx_p90"] or 0) >= 0.8 else ""),
        "+Lines": signed("+", row["lines_added"]), f"{MINUS}Lines": signed(MINUS, row["lines_removed"]),
        "Files": fmt_int(row["files"]), "12 weeks": ""} for row in docs["projects"]["projects"]]
    starts = [date(2026, 9, 10) + timedelta(weeks=n) for n in range(12)]  # the 12 weeks of 7 days that end on Dec 2
    assert page.rows("projects-weeks") == [{"Project": row["label"], **{
        fmt_day(start): fmt_usd(usd) for start, usd in zip(starts, row["weekly"], strict=True)}}
        for row in docs["projects"]["projects"]]
    sessions = docs["sessions"]["sessions"]
    assert len(sessions) == 20 and page.text("sessions").startswith("Sessions · top 20 by cost")
    assert page.rows("sessions-table") == [{
        "Start": start(row["started"]), "Project": row["project"], "Title": row["title"] or "(untitled)",
        "Model": row["model"].removeprefix("claude-"), "Time": fmt_duration(row["duration"]),
        "Prompts": fmt_int(row["prompts"]), "Cost": fmt_usd(row["cost"]["usd"], partial=row["cost"]["partial"]),
        "Ctx": fmt_pct(row["ctx_peak"]), "+Lines": signed("+", row["lines_added"]),
        f"{MINUS}Lines": signed(MINUS, row["lines_removed"]), "Agents": fmt_pct(row["delegated_share"]),
        "ID": row["session_id"][:8]} for row in sessions]

    code = docs["code"]
    assert page.text("code-lines").startswith(
        f"Lines · +{fmt_tokens(code['lines_added'])} {MINUS}{fmt_tokens(code['lines_removed'])} · "
        f"{fmt_count(code['files_created'] + code['files_edited'], 'file')} · {fmt_int(code['files_created'])} new · ")
    assert page.rows("code-days") == lines_per_day(code)
    assert page.rows("code-projects") == [{"Project": label, "+Lines": signed("+", added),
                                           f"{MINUS}Lines": signed(MINUS, removed), "Files": fmt_int(files)}
                                          for label, added, removed, files in code["by_project"][:5]]
    pushes = f"{fmt_int(code['pushes'])} push{'' if code['pushes'] == 1 else 'es'}"
    assert page.text("code-git") == (f"Git · {fmt_count(code['commits'], 'commit')} · {pushes} · "
                                     f"{fmt_count(code['prs'], 'pull request')}")

    tools = docs["tools"]
    assert page.rows("tools-table") == [{"Tool": row["name"], "Calls": fmt_int(row["calls"]),
                                         "Errors": fmt_int(row["errors"]), "Error rate": fmt_pct(row["error_rate"], 1),
                                         "Denied": fmt_int(row["denials"])} for row in tools["tools"]]
    assert page.rows("mcp-table") == [{"Server": row["name"], "Calls": fmt_int(row["calls"]),
                                       "Errors": fmt_int(row["errors"]), "Error rate": fmt_pct(row["error_rate"], 1),
                                       "Denied": fmt_int(row["denials"])} for row in tools["mcp_servers"]]
    assert page.rows("agents-table") == [{"Subagent type": name, "Agents": fmt_int(count)}
                                         for name, count in tools["agent_types"]]
    assert page.rows("workflows-table") == [{
        "Started": start(run["started"]), "Run": run["run_id"], "Agents": fmt_int(run["agents"]),
        "Tokens": fmt_tokens(run["tokens"]), "Cost": fmt_usd(run["cost"]["usd"], partial=run["cost"]["partial"])}
        for run in tools["workflows"][::-1]]

    context = docs["context"]
    assert page.rows("peak-bins") == [{"Peak context": row["bin"], "Sessions": fmt_int(row["sessions"]) + (
        " !" if row["sessions"] and n >= 8 else "")} for n, row in enumerate(context["peak_bins"])]
    assert page.rows("base-context") == [{"Project": row["project"], "Median": fmt_tokens(row["median_tokens"])}
                                         for row in context["base_context"]]
    turns = (f"{fmt_count(context['turns'], 'turn')} · median context {fmt_tokens(context['median_context'])} · "
             f"p90 {fmt_tokens(context['p90_context'])}")
    assert page.text("context-turns") == f"All threads · {turns}"
    assert page.text("context-cache") == (f"Cache hits · main thread {fmt_pct(context['cache_hit_main'])} · "
                                          f"agents {fmt_pct(context['cache_hit_delegated'])}")

    habits = docs["habits"]
    assert [page.text(f"dim-{dim['dimension']}").split()[:3] for dim in habits["dimensions"]] == [
        [dim["dimension"], *BADGES[dim["status"]]] for dim in habits["dimensions"]]
    assert page.rows("checks") == [{
        "Status": badge(result["status"]), "Check": result["id"], "Title": result["title"],
        "Found": result["value_text"], "Target": result["target_text"], "Advice": result["advice"],
        "Docs": (result["link"] or "").removeprefix("https://code.claude.com/docs/en/")}
        for result in habits["results"]]
    assert [row["Finding"] for row in page.rows("opportunities")] == [
        f"{result['title']}: {result['value_text']}" for result in habits["opportunities"]]

    limits = docs["limits"]
    assert limits["has_snapshots"] and limits["blocks"]
    assert page.rows("blocks") == [{
        "Start": start(block["start"]), "Tokens": fmt_tokens(block["tokens"]),
        "Cost": fmt_usd(block["cost"]["usd"], partial=block["cost"]["partial"]),
        "$/hour": fmt_usd(block["burn_usd_per_hour"], partial=block["cost"]["partial"]),
        "State": "active" if block["active"] else ""} for block in limits["blocks"][::-1][:10]]
    refused = {day: five + seven for day, five, seven in limits["hits_by_day"]}
    seven_day = dict(limits["daily_seven_day_max"])
    assert page.rows("limits-days") == [{
        "Day": day, "5-hour window": DASH if five is None else f"{five:.0f}%",
        "Weekly window": DASH if seven_day[day] is None else f"{seven_day[day]:.0f}%",
        "Refused": fmt_int(refused[day]) if day in refused else DASH} for day, five in limits["daily_five_hour_max"]]


def test_the_time_section_covers_what_ccstat_time_covers_with_the_same_flags(demo, run, tmp_path):
    year = demo.docs["time"]
    assert demo.page.text("time").startswith(f"Time · {year['label']}")  # the last 12 months, as `ccs stat time`

    make_demo(paths.config_dir(), today=NOW.date())
    code, _, err = run("html", "-o", str(tmp_path / "week.html"), "--period", "7d")
    week = body(run("time", "--json", "--period", "7d")[1])

    assert (code, err) == (0, "")
    page = Page((tmp_path / "week.html").read_text(encoding="utf-8"))
    assert page.text("time").startswith(f"Time · {week['label']}") and week["label"].startswith("last 7 days")
    assert page.rows("calendar") == [{"Day": day, "Prompts": fmt_metric("prompts", value)}
                                     for day, value in week["heatmap"].items()]


def test_project_and_model_filters_reach_every_section(demo):
    page, docs = demo.filtered, demo.docs

    assert page.text("title") == docs["filtered overview"]["title"].rsplit(" · ", 1)[0]
    assert "project payments · model opus" in page.text("title")
    kpi = docs["filtered overview"]["kpis"][0]
    assert page.text("kpi-cost").startswith(f"Cost {kpi['value']}") and kpi["value"] != demo.page.text("kpi-cost")
    assert [row["Project"] for row in page.rows("projects-table")] == [
        row["label"] for row in docs["filtered projects"]["projects"]] == ["payments-api"]
    assert page.rows("code-days") == lines_per_day(docs["filtered code"])


def test_anonymize_hides_project_names_titles_and_paths(demo):
    document = demo.anonymized.document

    for name in ("payments-api", "web-shop", "ml-pipeline", "Fix flaky checkout test", "Add retry to webhook sender"):
        assert name in demo.page.document and name not in document, name
    assert "/Users/demo" not in demo.page.document + document  # a project's path is never shown, only its name
    assert {row["Project"] for row in demo.anonymized.rows("projects-table")} >= {"project-a", "project-b"}
    assert demo.anonymized.rows("sessions-table")[0]["Title"] == "session-a"


# Escaping


def test_html_escapes_project_names(fake_claude: FakeClaude, run, tmp_path):
    title = '</title><script>alert("t")</script>'
    s = fake_claude.session(f"/work/{HOSTILE}", "s1")
    s.title(title)
    s.prompt(at(12, 1, 9))
    ids = s.assistant(at(12, 1, 9), output=10_000,
                      tool_uses=[("mcp__<i>srv</i>__get", {}), ("Skill", {"skill": "<u>s"})])
    s.tool_result(at(12, 1, 9, 1), ids[0])
    s.tool_result(at(12, 1, 9, 2), ids[1])
    other = fake_claude.session("/work/beta", "s2")
    other.prompt(at(12, 2, 9))
    other.assistant(at(12, 2, 9), model="claude-<em>&x", output=1_000)  # a model id that the price table lacks
    agent = s.subagent('<b class="x">')
    agent.task_prompt(at(12, 2, 10))
    agent.assistant(at(12, 2, 10), output=1_000)

    code, _, err = run("html", "-o", str(tmp_path / "page.html"))
    document = (tmp_path / "page.html").read_text(encoding="utf-8")
    page = Page(document)

    assert (code, err) == (0, "")
    for raw in (HOSTILE, title, "<script>", "<i>srv</i>", "<u>s", "<em>&x", '<b class="x">'):
        assert raw not in document, raw
    assert "&lt;img src=x onerror=alert(1)&gt;" in document
    assert {tag for tag, _ in page.elements}.isdisjoint({"img", "script", "i", "u", "em", "b"})
    assert not any(name.startswith("on") for _, attributes in page.elements for name in attributes)
    assert page.rows("projects-table")[0]["Project"] == HOSTILE  # shown as text, whole
    assert page.rows("sessions-table")[0]["Title"] == title
    assert page.rows("mcp-table")[0]["Server"] == "<i>srv</i>"
    assert "<em>&x" in [row["Model"] for row in page.rows("sessions-table")]
    assert page.rows("agents-table") == [{"Subagent type": '<b class="x">', "Agents": "1"}]
    assert any(tip.startswith(f"{HOSTILE}:") for tip in page.tooltips)  # and so in the tooltips
    assert page.title == "ccs stat · last 30 days (Nov 3 – Dec 2) · all projects"


# No data is not zero


def test_a_day_without_data_draws_no_mark_and_a_day_of_zero_draws_the_zero_step(demo):
    heatmap = demo.docs["time"]["heatmap"]
    cells = [cls.split() for cls in demo.page.classes("rect") if cls.startswith("cell ")]
    calendar = cells[:sum(value is not None for value in heatmap.values())]  # the calendar comes before the punch card

    assert any(value is None for value in heatmap.values()) and any(value == 0 for value in heatmap.values())
    assert [cls[1] == "h0" for cls in calendar] == [value == 0 for value in heatmap.values() if value is not None]
    day = next(day for day, value in heatmap.items() if value)
    assert f"{long_day(day)}: {fmt_count(int(heatmap[day]), 'prompt')}" in demo.page.tooltips
    assert f"{long_day('2025-12-13')}: no data" not in demo.page.tooltips  # no cell to hover on a day without data

    window = demo.docs["limits"]["daily_five_hour_max"]  # a day without a snapshot has no data
    chart = svg_of(demo.page.document, "5-hour window: the highest use of each day")
    runs = sum(1 for n, (_, used) in enumerate(window) if used is not None and (n == 0 or window[n - 1][1] is None))
    assert any(used is None for _, used in window) and runs > 1
    assert chart.count('class="axis"') == runs  # the axis stops under each day without data
    assert chart.count('class="bar"') == sum(1 for _, used in window if used)
    for day, used in window:
        assert f"<title>{long_day(day)}: {'no data' if used is None else f'{used:.0f}%'}</title>" in chart

    cost = demo.docs["overview"]["daily_cost"]
    chart = svg_of(demo.page.document, "Cost per day")
    assert any(row["usd"] == 0 for row in cost) and all(row["usd"] is not None for row in cost)
    assert chart.count('class="axis"') == 1  # under every day, those without a cent spent too
    assert chart.count('class="bar"') == sum(1 for row in cost if row["usd"])


# Colours


def test_the_page_follows_the_theme_palettes_in_both_colour_schemes(demo, fake_claude, run, tmp_path):
    style = demo.page.style
    light, dark = style.split("@media (prefers-color-scheme: dark)")

    for theme, block in ((LIGHT, light), (DARK, dark)):
        for n, color in enumerate(theme.heat):
            assert f"--h{n}: {color};" in block
        for n, color in enumerate(CATEGORICAL, 1):
            assert f"--c{n}: {color};" in block
        for status, color in STATUS.items():
            assert f"--{status}: {color};" in block
        assert f"--added: {theme.added};" in block and f"--muted: {theme.muted};" in block
    assert ':root[data-theme="dark"]' in dark and '<html lang="en">' in demo.page.document

    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))
    for theme in ("dark", "light"):
        code, _, err = run("html", "-o", str(tmp_path / f"{theme}.html"), "--theme", theme)
        document = (tmp_path / f"{theme}.html").read_text(encoding="utf-8")
        assert (code, err) == (0, "")
        assert f'<html lang="en" data-theme="{theme}">' in document
        assert f'<meta name="color-scheme" content="{theme}">' in document


# The command


def test_the_page_goes_to_the_cache_folder_by_default_and_open_hands_it_to_the_browser(fake_claude, run,
                                                                                     monkeypatch):
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))

    code, out, err = run("html", "--open")

    path = paths.cache_dir() / "ccstat-report.html"
    assert (code, out, err) == (0, f"Wrote {path}\n", "")
    assert path.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert opened == [path.as_uri()]


def test_output_takes_a_file_or_a_folder_and_without_open_no_browser_starts(demo, run, tmp_path, monkeypatch):
    monkeypatch.setattr("webbrowser.open", lambda url: pytest.fail(f"opened {url}"))

    assert demo.printed == f"Wrote {demo.path}\n"
    code, out, err = run("html", "-o", str(tmp_path))
    assert (code, out, err) == (0, f"Wrote {tmp_path / 'ccstat-report.html'}\n", "")


def test_the_page_is_the_persons_alone(fake_claude, run, tmp_path):
    """The page holds project names and session titles: under the usual umask, which lets every user read, it is
    0600."""
    fake_claude.session("/work/alpha", "s1").prompt(at(12, 1, 9))
    umask = os.umask(0o022)
    try:
        code, _, _ = run("html", "-o", str(tmp_path / "page.html"))
    finally:
        os.umask(umask)

    assert code == 0 and stat.S_IMODE((tmp_path / "page.html").stat().st_mode) == 0o600


def test_a_browser_that_cannot_be_found_is_said_and_the_page_stays(fake_claude, run, monkeypatch, tmp_path):
    monkeypatch.setattr("webbrowser.open", lambda url: False)

    code, out, err = run("html", "-o", str(tmp_path / "page.html"), "--open")

    assert (code, out) == (0, f"Wrote {tmp_path / 'page.html'}\n")
    assert err == "ccs stat: found no browser to open the page in\n" and (tmp_path / "page.html").exists()


def test_an_archive_without_data_gives_a_page_that_says_so_and_exits_zero(run, tmp_path):
    code, out, err = run("html", "-o", str(tmp_path / "page.html"))
    page = Page((tmp_path / "page.html").read_text(encoding="utf-8"))

    assert (code, err) == (0, "") and out == f"Wrote {tmp_path / 'page.html'}\n"
    assert page.text("overview").startswith(f"No Claude Code data found in {paths.config_dir()}.")
    assert "projects" not in page.ids() and not page.tables


def test_the_prompt_history_alone_gives_each_section_its_empty_state(fake_claude, run, tmp_path):
    for day in (25, 27):
        fake_claude.history(at(11, day, 9), "fix the test", "/work/alpha")  # no transcript at all

    code, _, err = run("html", "-o", str(tmp_path / "page.html"))
    page = Page((tmp_path / "page.html").read_text(encoding="utf-8"))

    assert (code, err) == (0, "")
    assert page.text("kpi-active_days") == "Active days 2 of 8 · streak 0"  # the history covers Nov 25 on
    assert page.text("time").startswith("Time · last 12 months")  # the history gives the calendar its prompts
    assert sorted(row["Prompts"] for row in page.rows("calendar") if row["Prompts"] not in (DASH, "0")) == ["1", "1"]
    for section, message in (("projects", "No projects with activity in this period."),
                             ("sessions", "No sessions in this period."), ("code", "No code changes in this period."),
                             ("tools", "No tool calls in this period."),
                             ("context", "No Claude Code responses in this period."),
                             ("habits", "No Claude Code sessions in this period."),
                             ("limits", "No Claude Code data for this period.")):
        assert message in page.text(section), section
    assert "Prompts by weekday and hour · no data: no transcript covers these days" in page.text("time")


def test_a_period_of_one_day_draws_its_day_no_wider_than_a_column(fake_claude, run, tmp_path):
    s = fake_claude.session("/work/alpha", "s1")
    s.prompt(at(12, 2, 9))
    s.assistant(at(12, 2, 9), output=10_000)

    code, _, err = run("html", "-o", str(tmp_path / "page.html"), "--period", "1d")
    page = Page((tmp_path / "page.html").read_text(encoding="utf-8"))
    daily = body(run("overview", "--json", "--period", "1d")[1])["daily_cost"]

    assert (code, err) == (0, "")
    widths = [float(attributes["width"]) for tag, attributes in page.elements
              if tag == "rect" and attributes.get("class", "") in ("spark last", "bar")]
    assert widths and max(widths) <= 24  # the tiles' columns of the one day, its mark, the projects' last week
    assert [(row["Day"], row["Cost"]) for row in page.rows("days")] == [("2026-12-02", fmt_usd(daily[0]["usd"]))]


def test_json_and_csv_are_for_the_other_commands(run, tmp_path):
    for flag in ("--json", "--csv"):
        code, out, err = run("html", "-o", str(tmp_path / "page.html"), flag)
        assert (code, out) == (1, "")
        assert err == "ccs stat: ccs stat html writes a page: --json and --csv go with the other commands\n"
    assert not (tmp_path / "page.html").exists()


def test_the_html_command_loads_no_rich_until_it_runs():
    code = ("import sys, ccs.stat.commands.html; "
            "sys.exit(1 if any(m == 'rich' or m.startswith(('rich.', 'ccs.stat.metrics')) "
            "for m in sys.modules) else 0)")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
