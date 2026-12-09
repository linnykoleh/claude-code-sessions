"""`ccs stat narrate`: a few paragraphs on the period, written by Claude through Claude Code (`claude -p`) from
aggregates alone. The payload is JSON of numbers and of ccs stat's own words: the period, the totals (lines and files
as `ccs stat code` counts them), the shares of the cost by kind of agent, by model and by effort as `ccs stat models`
splits it, the projects as P1, P2… in order of cost, the verdict, every check and the figures for information, and
the counts of /insights when it judged some of the period's sessions. It names no project, path, title, branch,
prompt, command, file, tool, MCP server, skill or agent type: a model the price table does not know counts as
'other', and so does an effort that is neither one of Claude Code's levels nor 'unknown' (a response that says
none); a check gives its value and target, never its advice, which can name an MCP server or a hook. --dry-run
prints the payload exactly as it would be sent, and sends nothing. The flags that narrow the data are named in it,
never their values.

Without --dry-run, ccs stat runs Claude Code's `claude` from PATH, in <cache>/narrate so that no project's CLAUDE.md or
settings apply, with the payload on stdin and only flags that `claude --help` lists (Claude Code 2.1.334): -p,
--safe-mode (none of the person's customizations: their CLAUDE.md and auto-memory stay out of the request, and their
plugins, hooks, MCP servers and skills neither load nor run; admin-managed (policy) settings and the hooks of managed
plugins still apply, as to every call of Claude Code), --no-session-persistence (the call is not saved among the
sessions, so ccs stat never counts it), --tools "" (no tool), --strict-mcp-config (no MCP server),
--disable-slash-commands (no skill), --model sonnet, --effort low, --max-budget-usd 0.10, --output-format json, and
--system-prompt with the text of narrate_prompt.txt, which ships beside this module (not --system-prompt-file or
--max-turns, which `claude --help` does not list; without tools the answer takes one turn). The call uses the
person's own Claude Code login and plan, as /insights does. The answer is kept in <cache>/narrate/<key>.json, the key
being the sha256 of the flags and the payload, so the same numbers are never sent twice; a call that fails is not
kept. The answer is printed as text with its control characters made harmless (ccs.stat.text.clean), never as markup.

A period without a response or a prompt is not sent, and the screen says so. A missing `claude`, a failed call or an
answer that is not Claude Code's JSON is one line on stderr and exit code 1."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from datetime import tzinfo
    from pathlib import Path

    from ..context import AppContext
    from ..metrics.dataset import Dataset

NAME = "narrate"
HELP = "Claude's read of the period (claude -p) from aggregates alone; --dry-run prints what is sent"
ORDER = 75
NEEDS_DATA = True

CLAUDE = "claude"
PROMPT_FILE = "narrate_prompt.txt"  # the system prompt, beside this module
FLAGS = ("-p", "--safe-mode", "--no-session-persistence", "--tools", "", "--strict-mcp-config",
         "--disable-slash-commands", "--model", "sonnet", "--effort", "low", "--max-budget-usd", "0.10",
         "--output-format", "json")
TIMEOUT = 180  # seconds for claude -p to answer
SCHEMA_VERSION = 1  # of the payload
TOP_PROJECTS = 10
FILTERS = ("project", "model")  # the flags that narrow the data, named in the payload without their values
EMPTY = "No Claude Code sessions in this period."
NO_CLAUDE = ("narrate runs Claude Code's `claude`, which is not on PATH; ccs stat narrate --dry-run shows what it "
             "would send")
WAITING = "waiting for claude -p"  # on a terminal's stderr while the call runs
_SAID = 200  # the most of an error's text that the message quotes


@dataclass(frozen=True)
class Narrative:
    """What `ccs stat narrate` shows, and what its --json carries, field by field."""

    label: str  # the period, e.g. 'last 30 days (Nov 3 – Dec 2)'
    empty: bool  # no response and no prompt in the period: nothing was sent
    text: str | None  # the answer, lines apart by '\n', control characters made harmless; None when empty
    cached: bool  # the answer was kept from an earlier run with the same numbers, and nothing was sent
    cost_usd: float | None  # what the call that wrote the answer cost, API-equivalent, as Claude Code reported it
    created: str | None  # when that call was made, ISO 8601
    key: str | None  # the sha256 of the call, its flags and its payload, which names the answer in the cache


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--dry-run", action="store_true",
                        help="print the JSON that would be sent to the model, and send nothing")


def run(ctx: AppContext, args: argparse.Namespace) -> int:
    from ._common import emit_json, load_dataset, load_store

    store = load_store(ctx)
    try:  # the payload reads the tables it needs, and the weeks of the projects, before the archive closes
        ds = load_dataset(ctx, args, store)
        payload = build_payload(ds, config_dir=ctx.config_dir,
                                filtered_by=[name for name in FILTERS if getattr(args, name, None) is not None])
        label, empty = ds.period.label, not ds.msgs and not ds.prompts
    finally:
        store.close()
    text = payload_text(payload)
    if getattr(args, "dry_run", False):
        sys.stdout.write(text)
        return 0
    if empty:  # nothing to tell, so nothing is sent
        narrative = Narrative(label=label, empty=True, text=None, cached=False, cost_usd=None, created=None, key=None)
    else:
        narrative = narrate(ctx, label, text)
    if getattr(args, "json", False):
        emit_json(narrative)
    else:
        _show(ctx, args, narrative)
    return 0


def build_payload(ds: Dataset, *, config_dir: Path, filtered_by: Sequence[str] = ()) -> dict[str, Any]:
    """The aggregates that `ccs stat narrate` sends: numbers and ccs stat's own words, nothing of a transcript's text
    (see the module's docstring). `filtered_by` names the flags that narrow `ds`. Reads the tables it needs and the 12
    weeks of the projects, and /insights' facets in `config_dir`: build it before the archive is closed."""
    from ..ingest.insights import build_insights, read_facets
    from ..metrics.checks import build_habits, cost_per_active_day
    from ..metrics.code import build_code
    from ..metrics.models import build_models, models_total
    from ..metrics.projects import build_projects
    from ..metrics.timeview import build_time

    days = ds.period.days()
    sessions = ds.active_session_ids()
    total, per_day = models_total(ds), cost_per_active_day(ds)
    cost, tokens = total.cost, total.tokens
    time = build_time(ds)
    code = build_code(ds)
    habits = build_habits(ds, config_dir=config_dir)
    projects = build_projects(ds)
    insights = build_insights(read_facets(config_dir), sessions)
    return {
        "schema_version": SCHEMA_VERSION,
        "period": {"first_day": days[0].isoformat(), "last_day": days[-1].isoformat(), "days": len(days),
                   "days_with_data": time.days_with_data, "active_days": time.active_days},
        "filtered_by": list(filtered_by),
        "totals": {
            "cost_usd": _usd(cost.usd),
            "cost_is_lower_bound": cost.partial,
            "cost_per_active_day_usd": None if per_day is None else _usd(per_day.usd),
            "sessions": len(sessions),
            "prompts": len(ds.prompts),
            "active_hours": _hours(time.active_time),
            "claude_hours": _hours(time.claude_time),
            "tokens": {"input": tokens.input, "output": tokens.output, "cache_read": tokens.read,
                       "cache_write": tokens.cache_write},
            "cache_read_share": _share(tokens.cache_share),
            "lines_added": code.lines_added,
            "lines_removed": code.lines_removed,
            "files_changed": code.files_created + code.files_edited,
        },
        "previous_period": _previous(ds),
        "cost_by_agent": _shares(total.by_agent_kind.items()),  # main, subagent, workflow: ccs stat's own words
        "cost_by_model": _shares(("other" if row.family == "other" else row.model, row.share)  # not in the table
                                 for row in build_models(ds)),
        "cost_by_effort": _shares((_effort(effort), share) for effort, share in total.by_effort.items()),
        "projects": [{"project": f"P{n}", "cost_share": _share(row.share), "sessions": row.sessions,
                      "lines_added": row.lines_added, "lines_removed": row.lines_removed, "files_changed": row.files}
                     for n, row in enumerate(projects[:TOP_PROJECTS], 1)],  # in the order of their cost
        "projects_total": len(projects),
        "verdict": {dim.dimension: dim.status for dim in habits.dimensions},
        "trend": {dim.dimension: dim.trend for dim in habits.dimensions} if habits.covered else None,
        "checks": [{"id": r.id, "dimension": r.dimension, "check": r.title, "status": r.status, "found": r.value_text,
                    "target": r.target_text, "usage_share": _share(r.impact)} for r in habits.results],
        "info": [{"id": figure.id, "figure": figure.title, "found": figure.value_text} for figure in habits.info],
        "insights": None if not insights.judged else {
            "sessions": insights.sessions, "judged": insights.judged, "achieved_share": _share(insights.achieved),
            "outcome": insights.outcome, "helpfulness": insights.helpfulness, "satisfaction": insights.satisfaction,
            "session_type": insights.session_type, "primary_success": insights.primary_success,
            "friction": insights.friction},
    }


def payload_text(payload: Mapping[str, Any]) -> str:
    """The payload as it is sent and as --dry-run prints it: indented JSON and a newline."""
    import json

    return json.dumps(payload, indent=2, ensure_ascii=False, allow_nan=False) + "\n"


def system_prompt() -> str:
    """The system prompt of the call: narrate_prompt.txt, which ships in this package."""
    from importlib import resources

    return resources.files(__package__).joinpath(PROMPT_FILE).read_text(encoding="utf-8")


def narrate(ctx: AppContext, label: str, payload: str) -> Narrative:
    """Claude's answer to `payload`: the one kept in the cache for the same call, or a new one from `claude -p`,
    which is then kept. Raises RuntimeError when `claude` is not on PATH or the call fails."""
    import hashlib
    import json
    import os
    import shutil

    argv = [*FLAGS, "--system-prompt", system_prompt()]
    key = hashlib.sha256(json.dumps([argv, payload], ensure_ascii=False).encode("utf-8")).hexdigest()
    folder = ctx.cache_dir / "narrate"
    kept = _kept(folder / f"{key}.json")
    cached = kept is not None
    if kept is None:
        found = shutil.which(CLAUDE, path=ctx.env.get("PATH"))
        if found is None:
            raise RuntimeError(NO_CLAUDE)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(f"cannot make {folder}: {exc.strerror or exc}") from None
        erase = _note(WAITING)
        try:
            answer = _call(os.path.abspath(found), argv, payload, folder, ctx.env)  # absolute: it runs in `folder`
        finally:
            erase()
        kept = {"text": answer["result"], "cost_usd": _number(answer.get("total_cost_usd")),
                "created": ctx.now.isoformat()}
        _keep(folder / f"{key}.json", kept)
    return Narrative(label=label, empty=False, text=_cleaned(kept["text"]), cached=cached, cost_usd=kept["cost_usd"],
                     created=kept["created"], key=key)


def _call(exe: str, argv: Sequence[str], payload: str, folder: Path, env: Mapping[str, str]) -> dict[str, Any]:
    """Runs `exe` with `argv` in `folder`, the payload on its stdin; its answer when it is Claude Code's JSON of a
    result with text, else RuntimeError with what went wrong in one line."""
    import json
    import subprocess

    try:
        done = subprocess.run([exe, *argv], input=payload.encode("utf-8"), capture_output=True, cwd=folder,
                              env=dict(env), timeout=TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"claude -p gave no answer in {TIMEOUT} s") from None
    except OSError as exc:
        raise RuntimeError(f"cannot run {exe}: {exc.strerror or exc}") from None
    try:
        answer = json.loads(done.stdout.decode("utf-8", errors="replace"))
    except ValueError:
        answer = None
    if (done.returncode == 0 and isinstance(answer, dict) and not answer.get("is_error")
            and answer.get("subtype", "success") == "success" and _said(answer.get("result"))):
        return answer
    raise RuntimeError(_failure(done.returncode, done.stderr, answer))


def _note(text: str) -> Callable[[], None]:
    """Shows `text` on stderr while a terminal waits, and gives what erases it; nothing when stderr is no terminal."""
    try:
        shown = sys.stderr.isatty()
    except (AttributeError, ValueError, OSError):  # no stderr, or a closed one
        shown = False
    if not shown:
        return lambda: None
    sys.stderr.write(text)
    sys.stderr.flush()

    def erase() -> None:
        sys.stderr.write("\r" + " " * len(text) + "\r")
        sys.stderr.flush()

    return erase


def _failure(code: int, stderr: bytes, answer: object) -> str:
    """What went wrong in one line: what Claude Code's JSON says of its error, else the first line of its stderr when
    it failed, else that it gave no answer."""
    if isinstance(answer, dict) and (answer.get("is_error") or answer.get("subtype", "success") != "success"):
        said = [text for text in (_said(answer.get("subtype")), _said(answer.get("result")))
                if text and text != "success"]
        return ": ".join(["claude -p failed", *said])
    if code != 0:
        line = next((_said(line) for line in stderr.decode("utf-8", errors="replace").splitlines() if line.strip()),
                    None)
        return f"claude -p failed (exit {code})" + (f": {line}" if line else "")
    return "claude -p gave no answer in JSON"


def _said(value: object) -> str | None:
    """A text of Claude Code's answer for a message: one line, control characters made harmless, cut to _SAID
    characters; None for no text."""
    from ..text import clean

    if not isinstance(value, str) or not value.strip():
        return None
    return clean(" ".join(value.split()))[:_SAID]


def _cleaned(text: str) -> str:
    """The answer for the screen and --json: its lines, each with its control characters made harmless."""
    from ..text import clean

    return "\n".join(clean(line).rstrip() for line in text.strip().splitlines())


def _kept(path: Path) -> dict[str, Any] | None:
    """The answer kept at `path`: its text, cost and time; None when there is none, or none that reads right."""
    import json

    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(kept, dict) or not _said(kept.get("text")):
        return None
    created = kept.get("created")
    return {"text": kept["text"], "cost_usd": _number(kept.get("cost_usd")),
            "created": created if isinstance(created, str) else None}


def _keep(path: Path, kept: Mapping[str, Any]) -> None:
    """Writes the answer to `path` whole or not at all; a cache that cannot be written costs a call next time."""
    import json
    import os
    from contextlib import suppress

    part = path.with_name(f".{path.name}.{os.getpid()}.part")
    try:
        part.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        os.replace(part, path)
    except OSError:
        with suppress(OSError):
            part.unlink(missing_ok=True)


def _show(ctx: AppContext, args: argparse.Namespace, narrative: Narrative) -> None:
    """The title, the answer as plain text that wraps at the width, and where it came from; for an empty period, a
    message that says so and what to try."""
    from rich.console import Group
    from rich.text import Text

    from ..render.table import empty_screen
    from ._common import empty_hint, show, theme_for

    theme = theme_for(ctx, args)
    title = f"Narrative · {narrative.label}"
    if narrative.text is None:
        show(ctx, empty_screen(title, EMPTY, empty_hint(args), theme))
        return
    body = [Text(line) for line in narrative.text.split("\n")]
    show(ctx, Group(Text(title, style="bold", no_wrap=True, overflow="ellipsis"), Text(), *body, Text(),
                    Text(_source(narrative, ctx.tz), style=theme.muted)))


def _source(narrative: Narrative, tz: tzinfo) -> str:
    """Where the answer came from: 'by Claude (claude -p) from the aggregates of --dry-run · $0.01 API-equivalent',
    or, for one kept from an earlier run, when that was."""
    from datetime import datetime

    from ..render.fmt import fmt_usd

    if narrative.cached:
        try:
            when = datetime.fromisoformat(narrative.created or "").astimezone(tz).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            when = "an earlier run"
        return f"kept from {when} · nothing was sent this time"
    cost = "" if narrative.cost_usd is None else f" · {fmt_usd(narrative.cost_usd)} API-equivalent"
    return f"by Claude (claude -p) from the aggregates of --dry-run{cost}"


def _previous(ds: Dataset) -> dict[str, Any] | None:
    """The cost and sessions of the previous period of equal length, when the transcripts cover all of it."""
    from ..metrics.aggregate import total_cost

    previous = ds.previous
    if previous is None or not ds.coverage.covers_period(previous.period):
        return None
    cost = total_cost(previous.msgs)
    return {"cost_usd": _usd(cost.usd), "cost_is_lower_bound": cost.partial,
            "sessions": len(previous.active_session_ids())}


def _shares(named: Iterable[tuple[str, float | None]]) -> dict[str, float | None]:
    """The shares of `ccs stat models` (metrics.models) under the names the payload gives them, in the order they come,
    rounded. The shares of one name add up; a share that is unknown (None: no price) adds nothing, so a name's share
    is None only when all of its shares are."""
    merged: dict[str, float | None] = {}
    for name, share in named:
        known = merged.get(name)
        merged[name] = share if known is None else known + (share or 0.0)
    return {name: _share(share) for name, share in merged.items()}


def _effort(effort: str) -> str:
    """An effort of `ccs stat models` as the payload names it: one of Claude Code's levels or UNKNOWN_EFFORT (a response
    that says none) as it is, and any other text of a transcript 'other'."""
    from ..metrics.models import EFFORTS, UNKNOWN_EFFORT

    return effort if effort in EFFORTS or effort == UNKNOWN_EFFORT else "other"


def _usd(usd: float) -> float:
    return round(usd, 2)


def _share(share: float | None) -> float | None:
    return None if share is None else round(share, 3)


def _hours(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds / 3600, 1)


def _number(value: object) -> float | None:
    """A finite number of Claude Code's JSON; None for anything else."""
    import math

    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)
