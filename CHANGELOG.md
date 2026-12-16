# Changelog

The releases of ccs up to 0.7.0 are described in their commits (`git log`); this file starts with `ccs stat`.

## 0.8.1 (2026-12-16)

- **The first run of `ccs` shows what it is doing**: a line counts the sessions as they are read
  (`reading sessions, preparing cache ████████░░░░░░░░░░░░ 142/389`), then says when the prices are downloaded. Two
  processes read the sessions, and they read the text for the search too, so the first search no longer waits for it.
  Ctrl-C keeps what was read: the next run goes on from there.

## 0.8.0 (2026-12-11)

The statistics of your Claude Code usage, until now a separate tool named ccstat, are part of ccs.

- **`ccs stat`** opens a board in your browser (`--no-open` only writes it), in the look of Apple's own apps, light or
  dark as the system is or as its switch picks, on four pages: **Overview** (sessions, agent time, cost and tokens with
  their trend; bars by day, stacked by project, with the daily average; the top insights), **Projects** (the projects
  ranked, and each one's detail), **Usage** (the last 14 days, the past year as a grid of dots, prompts by hour and
  weekday, models, tokens, records) and **Insights** (ccs stat's habit checks back on the board: cache hit rate, cache
  rebuilds, long context, max effort, agents on top models, checks after edits, failed edits, permission prompts,
  interruptions, limit hits, hook failures and spend per day, each with a tip and a link to Claude Code's docs). The
  page picks the period, the projects (a click on each in the list) and a metric itself, loads nothing and runs only
  its own script. There is no `ccs stat board`: `ccs stat` alone opens it. `ccs` alone still opens the session list,
  and `ccs --help` names `ccs stat`.
- **ccstat's screens are gone**: the window (`ccstat tui`), `overview`, `habits` and the verdict of its checks,
  `projects`, `project`, `models`, `time`, `code`, `tools`, `context`, `limits`, `daily`, `weekly`, `monthly`, the HTML
  report (`html`), `narrate`, `/ccstat` in Claude Code (`claude-command`), `record` for the status line, and with them
  `sessions`, `session` and `verify`. What stays besides the board: `prices` (and `prices update`), `sync` for a hook
  and `update`.
- **The list of `ccs`** has no table of totals on top any more (today, 7 and 30 days, all, the top projects): the board
  of `ccs stat` shows them, so the list opens with its keys and its sessions.
- **One package**, `claude-code-sessions-cli`, of one version: it needs Python 3.11 or later (3.9 before) and rich.
  `ccs stat update` installs ccs from this repository (`CCS_REPO`, no longer `CCSTAT_REPO`).
- **What stays**: the archive of the statistics in `~/.local/share/ccstat`, their cache in `~/.cache/ccstat` and the
  `CCSTAT_*` variables, so an archive that ccstat kept is read as it is.
- **One installer**: `install.sh --uninstall` also removes the statistics' cache, and `--uninstall --purge` their
  archive. ccstat's own `install.sh` is gone.
- **For maintainers**: the tests of both are one suite (`tests/`, the statistics' in `tests/stat/`), and ruff checks
  the code of `ccs stat`. ccstat's CI and release workflows are not kept: the checks run on the developer's machine
  (`mise run test`, `mise run lint`).

## ccstat, before it joined ccs

### ccstat 0.3.0 (2026-12-03)

The screens on an HTML page, in an interactive window and inside Claude Code, what a model makes of your work, and
newer prices without a new version.

- **`ccstat html`**: the overview, time, projects, sessions, code, tools, context, habits and limits on one HTML page,
  with charts that show each value on hover and a table of each chart's numbers. The page loads nothing, so opening it
  sends nothing. `--open` opens it in your browser, `-o` writes it somewhere other than ccstat's cache folder, and
  `--anonymize` hides project names and titles before you share it.
- **`ccstat tui`**: the screens in one interactive window, a tab each. Enter opens a project or a session as
  `ccstat project` and `ccstat session` show them, and Esc goes back. It needs Textual, which comes with the `tui`
  extra.
- **`/ccstat` inside Claude Code**: `ccstat claude-command install` adds it, and it shows any ccstat screen in the
  session, to you alone and at no token cost. `uninstall` takes it away and `status` says whether it is there. It
  writes three files in `skills/ccstat/` of Claude Code's folder and changes no setting.
- **`ccstat habits --insights`**: how Claude Code's `/insights` judged the period's sessions (outcome, helpfulness,
  satisfaction, kind of session, success and friction) and how many of them it judged, from its fields that take a
  value from a fixed list, never its free text.
- **`ccstat narrate`**: three short paragraphs on the period, written by Claude through your own Claude Code and plan
  (`claude -p --safe-mode`, at most $0.10 API-equivalent a call) from aggregates alone, with your projects as P1, P2
  and so on. `--dry-run` prints exactly what would be sent, and an answer is kept, so the same numbers are never sent
  twice.
- **`ccstat prices update`**: fetches LiteLLM's price list, checks it and keeps its Claude models in a cache, so a
  model released after your `ccstat` gets a price; the shipped table stays the base. `CCSTAT_OFFLINE=1` keeps it off
  the network.
- **For maintainers**: a tag `v<version>` lints, tests and builds `ccstat` and publishes it to PyPI by trusted
  publishing, once that is set up on PyPI; `scripts/check_prices.py` compares the shipped prices with Anthropic's
  pricing page.

### ccstat 0.2.0 (2026-12-03)

A screen for each part of the main one, the habit checks in full, and a demo to watch.

- **`ccstat habits`**: the verdict in four dimensions, up to three strengths and three opportunities, each with the
  share of your usage it is about and its page of Claude Code's docs, each dimension against the previous period when
  the transcripts cover it, and every check in detail. Six new checks: A5 (the agents' model), A6 (workflow size), B1
  (main-thread turns over 400K), D2 (hook failures), B3 (the lines of CLAUDE.md and AGENTS.md, counted and never kept)
  and C3 (interruptions); and two figures for information, F1 (the rhythm of your work) and F2 (parallel sessions).
- **`ccstat project NAME`** and **`ccstat session ID`**: one project, found by part of its name, or one session, found
  by the first characters of its id, in detail.
- **`ccstat code`**: lines added and removed per day as bars on both sides of one axis, by project and by kind of
  agent, files created and edited, commits, pushes, pull requests, web pages and the cost per 100 lines.
- **`ccstat context`**: the sessions' peak context in bins of their model's window, turns over 200K and 400K,
  compactions, each project's base context, cache hits, and the cache rebuilt after breaks with its cost.
- **`ccstat tools`**: tool calls with their errors and denials, MCP servers, skills, subagent types, and workflow runs
  with their agents, tokens and cost.
- **`ccstat models`**: each model's cost, share and tokens, and its cost by kind of agent and by effort.
- **`ccstat daily`**, **`weekly`** and **`monthly`**: tokens by kind and cost per day, week or month; `--breakdown`
  adds each model's cost.
- **`ccstat verify`**: each session's cost and lines against what Claude Code recorded itself, the spread of the
  ratios with the sessions far below it flagged, and an offline check against ccusage when it is installed.
- **`ccstat time`** shows the time Claude worked, the union of its turns, beside your active time.
- **Colours**: `--theme auto` asks the terminal for its background colour (OSC 11, 100 ms at most, never over SSH)
  when `COLORFGBG` does not say; in a terminal of 16 colours the calendars draw their levels by density, `· ░ ▒ ▓ █`.
- **A demo**, recorded in a terminal from made-up data as an animated SVG and a GIF (`demo/record_gif.py`), and
  screenshots of the new screens in the README.
- **Fixes**: `ccstat update` takes the first uv that runs, from `~/.local/bin` first, then each one on PATH.

### ccstat 0.1.0 (2026-12-03)

The first release: statistics of your Claude Code usage in the terminal.

- **`ccstat`**, the main screen: the cost, sessions and prompts, tokens, lines changed, context and active days of
  the last 30 days (or `--period`, `--since`, `--until`), with trends against the period before; the cost of each
  day; a calendar of the last 12 months; the top projects, the models and the spend by kind of token; the limits;
  and the verdict of the habit checks.
- **The verdict** grades limits, quality, autonomy and spend by nine rule-based checks (limit hits, window peaks, max
  effort, tests after the last edit, tool errors, permission prompts, spend per active day, cache hit rate, cache
  rebuilt after breaks), each with a figure and what to do. It spends no tokens. `CCSTAT_MUTE` turns checks off.
- **`ccstat projects`** and **`ccstat sessions`**: tables of the projects and the top sessions with cost, context,
  lines added and removed, files changed and the share of subagents and workflows.
- **`ccstat time`**: a calendar of the year in prompts, sessions, cost, tokens, active hours or lines, prompts by
  weekday and hour, active days and streaks.
- **`ccstat limits`**: how full the 5-hour and weekly windows ran each day, the requests refused because a window was
  full, and the 5-hour blocks with tokens, cost and burn rate.
- **`ccstat record`** keeps the window percentages that Claude Code gives only to the status line, so `ccstat limits`
  has their history.
- **Costs** are API-equivalent at list price, from a built-in price table with each model's five rates, fast mode,
  long-prompt rates, US inference and web searches (`ccstat prices`). A model without a price makes the cost a lower
  bound (`$X+`).
- **An archive** of the numbers, never the text, that outlives Claude Code's cleanup of old transcripts and fills
  earlier days from your prompt history. `ccstat sync` updates it from a hook.
- **Every screen** fits terminals from 60 columns and, with `--compact`, 24 rows, and prints `--json`; the tables
  print `--csv`. `--anonymize` hides project names, paths and titles; `--tz` counts days in another time zone.
- **Install** with one command (`curl … | bash`) on macOS and Linux, with nothing but curl; upgrade with
  `ccstat update`.
