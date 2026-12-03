# ccs stat — Claude Code statistics

`ccs stat` shows how you use [Claude Code](https://docs.anthropic.com/en/docs/claude-code), in the terminal: what it
costs by project, session, model and day, how full the context gets, how many lines Claude changed, how close you run
to your plan's limits, and which habits cost you the most. It reads Claude Code's own files on your computer, keeps an
archive of the numbers (never the text) that outlives Claude Code's cleanup of old sessions, and judges your habits by
rules, without spending a token. The same screens open in an interactive window, on one HTML page and inside Claude
Code as `/ccstat`. It comes with [ccs](../README.md): install ccs and run `ccs stat`.

![ccs stat in a terminal: the main screen with the cost, sessions, tokens, code, context and active days of the last 30 days, the cost per day, a year of activity, the top projects, models, limits and the verdict of the habit checks; then ccs stat habits with strengths and opportunities, ccs stat code with lines added and removed per day, ccs stat context, ccs stat time with a calendar of the year, and ccs stat models](../demo/stat/ccs-stat.svg)

## Install and upgrade

`ccs stat` comes with ccs: [its install command](../README.md#install) installs both, and the statistics need nothing
more than the session list does. `ccs stat update` installs the latest ccs over yours with uv and says what changed, as
the install command does (`Upgraded ccs 0.5.0 -> 0.6.0`); [Upgrade](../README.md#upgrade) lists the other ways.
`ccs stat --version` shows the version you have.

`ccs stat tui`, the interactive window, also needs [Textual](https://github.com/Textualize/textual), which the other
commands do not: [Interactive window](#interactive-window) shows how to install ccs with it. `ccs stat update` and the
install script install ccs without the `tui` extra, so run that line again afterwards. If you added
[`/ccstat`](#ccstat-in-claude-code) to Claude Code, `ccs stat claude-command` says whether it needs
`ccs stat claude-command install` again.

## Usage

```bash
ccs stat                             # the last 30 days at a glance, and a year of activity
ccs stat --period 90d --project api  # 90 days of the projects whose path contains "api"
ccs stat habits                      # which habits cost you the most, and what to do
ccs stat projects                    # a table of projects
ccs stat project payments            # one project in detail
ccs stat sessions --sort ctx         # the sessions that filled the context most
ccs stat session 3f2a                # one session in detail, by the first characters of its id
ccs stat code                        # lines added and removed per day
ccs stat weekly --breakdown          # tokens and cost per week, and each model's cost
ccs stat time --metric cost          # a calendar of the year by cost
ccs stat limits                      # the 5-hour and weekly windows
ccs stat html --open                 # every screen on one HTML page, in your browser
ccs stat tui                         # the screens in one interactive window
ccs stat sessions --json             # the same numbers, for a script
```

| Command | Shows |
|---|---|
| `ccs stat` | the main screen: tiles with trends against the previous period (cost, sessions and prompts, tokens, code, context, active days), cost per day, a calendar of the last 12 months, the top projects, models, spend by kind of token, the limits and the [verdict](#the-verdict) |
| `ccs stat habits` | the [habit checks](#the-verdict) in four dimensions: the verdict, up to three strengths and three opportunities with what to do and the share of your usage each is about, the trend against the previous period, and every check in detail with its docs page |
| `ccs stat projects` | each project: cost and share, sessions, cost per session, context, lines added and removed, files changed, cost in each of the last 12 weeks |
| `ccs stat project NAME` | one project in detail, found by its name or part of it: cost, sessions, tokens, code and context, its cost per day, its costliest sessions, models, tools and the habit checks on it alone |
| `ccs stat sessions` | the top 20 sessions by cost: start, project, title, model, time, prompts, cost, peak context, lines, and the share that subagents and workflows spent |
| `ccs stat session ID` | one session in detail, found by the first characters of its id: cost per hour, tokens by kind, the main thread, subagents and workflows apart, tools, edits, compactions, and its cost against Claude Code's own |
| `ccs stat code` | lines added and removed per day as bars on both sides of one axis, by project and by kind of agent, files created and edited, commits, pushes, pull requests, web pages fetched and the cost per 100 lines |
| `ccs stat context` | the sessions' peak context in bins of their model's window, turns over 200K and 400K, compactions, each project's base context, cache hits of the main thread and the agents, and the cache rebuilt after breaks with its cost |
| `ccs stat tools` | tool calls with their errors and denials, MCP servers, skills, subagent types, and workflow runs with their agents, tokens and cost |
| `ccs stat models` | each model's cost, share and tokens, and its cost by kind of agent (main thread, subagents, workflows) and by effort |
| `ccs stat daily`, `weekly`, `monthly` | a table of each day, week or month with its tokens by kind and its cost: the last 30 days, 12 weeks or 12 months |
| `ccs stat time` | a calendar of the last 12 months, prompts by weekday and hour, active days, streaks, the most active day, and the time Claude worked beside your active time |
| `ccs stat limits` | how full the 5-hour and weekly windows ran each day, the requests refused because a window was full, and the 5-hour blocks with tokens, cost and burn rate |
| `ccs stat verify` | each session's cost and lines against what Claude Code recorded itself, the spread of the ratios with the sessions far below it flagged, and a check against [ccusage](https://github.com/ccusage/ccusage) when it is installed |
| `ccs stat html` | the screens on one HTML page, with charts that show each value on hover ([HTML report](#html-report)) |
| `ccs stat tui` | the screens in one interactive window, where Enter opens a project or a session ([Interactive window](#interactive-window)) |
| `ccs stat narrate` | a few paragraphs on the period, written by Claude through your Claude Code from aggregates alone ([/insights and narrate](#insights-and-narrate)) |
| `ccs stat prices` | the price table behind every dollar figure; `ccs stat prices update` fetches newer prices ([Newer prices](#newer-prices)) |
| `ccs stat record` | keeps a snapshot of the status line's JSON, read from stdin ([Limits history](#limits-history)) |
| `ccs stat sync` | brings the archive up to date and prints nothing, for a hook ([Keep more history](#keep-more-history)) |
| `ccs stat claude-command` | adds `/ccstat` to Claude Code (`install`), takes it away (`uninstall`) or says whether it is there (`status`) ([/ccstat in Claude Code](#ccstat-in-claude-code)) |
| `ccs stat update` | installs the latest ccs, with its statistics ([Install and upgrade](#install-and-upgrade)) |

Every command takes these flags:

| Flag | Meaning |
|---|---|
| `--period 7d\|30d\|90d\|ytd\|all` | the period; 30 days by default |
| `--since`, `--until YYYY-MM-DD` | the first and the last day, both included |
| `--project NAME` | only the projects named NAME or whose path contains it |
| `--model MODEL` | only a model id or a family: `opus`, `sonnet`, `haiku`… |
| `--json`, `--csv` | the screen's numbers as JSON, or its table as CSV (every screen but the main one and `prices`); `html` and `tui` take neither |
| `--compact` | fit a terminal of 24 rows |
| `--anonymize` | show project-a, project-b… and session-a… in place of project names, paths and titles, for screenshots and pages you share |
| `--tz ZONE` | count days in this time zone, such as `Europe/Kyiv`, not the system's |
| `--color auto\|always\|never`, `--theme auto\|dark\|light`, `--width N` | how it is drawn ([Colours](#colours)) |
| `--refresh` | read every transcript again |

`ccs stat`, `ccs stat time` and `ccs stat tui` take `--metric prompts|sessions|cost|tokens|hours|lines` for the calendar,
and `ccs stat time` takes `--year 2026`. `ccs stat projects` and `ccs stat sessions` take `--sort` and `--top N`,
`ccs stat verify` takes `--top N` and `--no-ccusage`, and `ccs stat daily`, `weekly` and `monthly` take `--breakdown` for
each model's cost under each row. `ccs stat habits --insights` adds how Claude Code's `/insights` judged the sessions
([/insights and narrate](#insights-and-narrate)). `--no-advice` leaves the verdict out of the main screen and of
`ccs stat project`, and the strengths, opportunities and advice out of `ccs stat habits`, and out of their tabs in
`ccs stat tui`. `ccs stat COMMAND --help` lists everything.

The first run reads all your transcripts, a few seconds for a few GB; after that, only the files that changed.

### Colours

`--theme auto`, the default, picks the dark or the light theme by your terminal's background: by `COLORFGBG` when
the terminal sets it, else by the colour the terminal answers when asked (OSC 11, waiting 100 ms at most, and only
when the output is a terminal in colour: not with `--color never`, nor with `NO_COLOR` unless `--color always`). With
no answer it takes the dark theme; `--theme light` or `--theme dark` decides.
Over SSH (`SSH_CONNECTION` or `SSH_TTY` set) it does not ask, because the answer could arrive after the 100 ms and
land on your prompt, so there it takes the dark theme unless `COLORFGBG` or `--theme` says otherwise. Text keeps your
terminal's own colour, so only the marks change with the theme.

Colours are 24-bit when `COLORTERM` is `truecolor` or `24bit`, 256 when `TERM` ends in `256color` or `kitty`, and
else the 16 standard ones. In 16 colours the four blues of a calendar would look alike, and with no colour at all (a
pipe, `NO_COLOR`, `--color never`) they would not show, so in 16 colours or none the calendars draw their levels by how
much of the cell they fill, `· ░ ▒ ▓ █`. A status carries its word (`✓ GOOD`, `▲ WATCH`, `✗ FIX`, `· N/A`), whatever
colour the terminal makes of it, except on the verdict's line, which gives each side its mark alone and writes `n/a`
for a side without data: `limits ▲ · quality ✗ · autonomy ✓ · spend n/a`.

### The verdict

The main screen grades four sides of how you work, each by the worst of its checks: limits, quality, autonomy and
spend. It shows the problems worth acting on first, each with a figure and what to do, then your strengths. A problem
is shown when it is about a tenth of your usage or more, as `/usage` advises, or when the failure it counts happened
five times. `ccs stat habits` shows the whole report: up to three strengths and three opportunities, each side against
the previous period, and every check with its figure, target, advice and page of Claude Code's docs. A check needs a
minimum sample in the period (10 sessions for most); below it the check says N/A.

| Check | Side | Looks at | Good |
|---|---|---|---|
| L1 | limits | requests refused (429) because a window was full | none |
| A3 | limits | the share of usage at max effort | under 10 % |
| L2 | limits | days on which the 5-hour window reached 90 % or a weekly one 80 % ([snapshots](#limits-history)) | none |
| A5 | limits | the agents' usage on Opus, Fable or Mythos, once agents spend 30 % of the cost | under 50 % |
| A6 | limits | workflow runs with more than 25 agents or 1.5M tokens | none |
| B1 | limits | the main thread's cost on turns with more than 400K tokens of context | under 10 % |
| C1 | quality | sessions that edit code and run a test, lint or build after the last edit | 70 % or more |
| D1 | quality | edits that fail, and calls of each MCP server that fail | under 2 % and 5 % |
| D2 | quality | hooks that failed, so that the action went ahead without their check | none |
| B3 | quality | the lines of the longest `CLAUDE.md` or `AGENTS.md` (counted, never kept) | 200 or fewer |
| E1 | autonomy | tool calls that waited for your permission | under 1 in 100 |
| C3 | autonomy | sessions in which you interrupted Claude 3 times or more | none |
| A0 | spend | dollars per active day (Claude Code's docs: $13 on average, under $30 for 90 % of people) | $30 or less |
| A1 | spend | cache reads as a share of all input, for the main thread and for agents | 90 % or more |
| A2 | spend | what writing the cache again after breaks cost, as a share of the main thread's cost | under 3 % |

`ccs stat habits` also shows two figures for information, never graded: F1, the rhythm of your work (active days, the
longest streak, the busiest hour, weekends), and F2, the share of your active time with two sessions or more at once.
The thresholds, texts and links are in [`checks.toml`](../src/ccs/stat/metrics/checks.toml). To turn checks or figures
off, list them in `CCSTAT_MUTE`, as in `CCSTAT_MUTE=A3,D1 ccs stat`.

## Screens

The screens fit terminals from 60 columns up, and `--compact` fits 24 rows. These are drawn from made-up data
([`demo/stat/render_svg.py`](../demo/stat/render_svg.py)); the animation at the top is recorded from the same data in
a terminal ([`demo/stat/record_gif.py`](../demo/stat/record_gif.py)), also as a [GIF](../demo/stat/ccs-stat.gif).

`ccs stat`: the last 30 days at a glance.

![ccs stat: tiles with the cost, sessions, tokens, code, context and active days of the last 30 days, the cost per day, a year of activity, the top projects, models, spend by kind of token, the limits and the verdict of the habit checks](../demo/stat/overview.svg)

`ccs stat habits`: the verdict, strengths, opportunities and every check.

![ccs stat habits: the verdict in four dimensions, three strengths, three opportunities with what to do and the docs page, the trend against the previous period, the 15 checks in detail and two figures for information](../demo/stat/habits.svg)

`ccs stat projects`: what each project cost and what was done in it.

![ccs stat projects: a table of projects with cost, share, sessions, cost per session, context, lines added and removed, files and a 12-week trend](../demo/stat/projects.svg)

`ccs stat project payments`: one project in detail.

![ccs stat project payments: the payments-api project's cost and share, sessions, tokens, code and context, its cost per day, its costliest sessions with their ids, its models and tools, and the verdict of the habit checks on it alone](../demo/stat/project.svg)

`ccs stat sessions`: the sessions that cost the most.

![ccs stat sessions: the top 20 sessions by cost with start, project, title, model, time, prompts, cost, context, lines and the share of agents](../demo/stat/sessions.svg)

`ccs stat session ID`: one session in detail, here the first that `ccs stat sessions` lists.

![ccs stat session: the costliest session of the month with its id, time, cost, tokens, context and code, its cost and lines against Claude Code's own record, its cost per hour, the main thread and its subagent apart, its spend by kind of token and its tool calls](../demo/stat/session.svg)

`ccs stat code`: the lines Claude added and removed.

![ccs stat code: lines added and removed per day as bars on both sides of one axis, the share of the main thread, subagents and workflows, commits, pushes and pull requests, web pages fetched, and lines by project](../demo/stat/code.svg)

`ccs stat context`: how full the context ran and how well the cache held.

![ccs stat context: turns, long turns, compactions, cache hits and rebuilds after breaks, the sessions' peak context in bins of 10 % of the window, and each project's base context](../demo/stat/context.svg)

`ccs stat tools`: tool calls, their errors, MCP servers, agents and workflows.

![ccs stat tools: calls, errors, error rate and denials per tool and per MCP server, skills, subagent types, and workflow runs with their agents, tokens and cost](../demo/stat/tools.svg)

`ccs stat models`: what each model cost, by kind of agent and by effort.

![ccs stat models: each model's cost, share, tokens and split between the main thread, subagents and workflows, then each model's cost by effort](../demo/stat/models.svg)

`ccs stat daily`: tokens and cost per day (`weekly` and `monthly` per week and month).

![ccs stat daily: a table of the last 30 days with input, output, cache write, cache read and total tokens and the cost of each day, and the total](../demo/stat/daily.svg)

`ccs stat time`: a calendar of the year, prompts by weekday and hour, streaks.

![ccs stat time: active days, streaks, the most active day and the time Claude worked; a calendar of the last 12 months, blank before the data starts; prompts by weekday and hour](../demo/stat/time.svg)

`ccs stat limits`: the 5-hour and weekly windows, refused requests and 5-hour blocks.

![ccs stat limits: the highest use of the 5-hour and weekly windows each day, the requests refused because a window was full, and the newest 5-hour blocks with tokens, cost and burn rate](../demo/stat/limits.svg)

`ccs stat verify`: each session's cost and lines against what Claude Code recorded itself.

![ccs stat verify: ccs stat's cost as a share of Claude Code's own over 42 sessions, the median and spread of the ratios, the lines that match, the ratios in six bins, and the two sessions flagged below 0.85](../demo/stat/verify.svg)

## HTML report

`ccs stat html` writes the screens on one HTML page: the overview, time, projects, sessions, code, tools, context,
habits and limits, with charts. Hover a column, a cell or a bar for its value; under each chart, a folded table named
Numbers holds the values it draws. The numbers are those of each command's `--json`, and the page takes the same
flags: `--period`, `--since`, `--until`, `--project`, `--model`, `--tz` and `--anonymize`. Its time section covers
the last 12 months, as `ccs stat time` does, unless a period flag says otherwise.

```bash
ccs stat html                              # write the page and print where it went
ccs stat html --open                       # and open it in your browser
ccs stat html -o report.html --anonymize   # a page to share, with project-a, project-b… for the names and titles
```

The page goes to `ccstat-report.html` in ccs stat's cache folder (`$XDG_CACHE_HOME/ccstat`, else `~/.cache/ccstat`),
away from your projects and their git repositories, unless `-o` names another file, or an existing folder to write
`ccstat-report.html` in. It follows your browser's light or dark scheme; `--theme light` or `--theme dark` keeps it in
one.

It is one file with no script, font, image or link out, and its Content-Security-Policy blocks every request, so
opening it sends nothing anywhere. It does show your project names, session titles and session ids: for a page you
share, `--anonymize` puts project-a, project-b… and session-a… in place of the names and titles.

## Interactive window

`ccs stat tui` opens the screens in one window of your terminal, a tab each: Overview, Projects, Sessions, Time, Code,
Tools, Context, Habits and Limits. Each tab shows what the command of its name prints, drawn for the width of the
window and drawn again when the window changes.

| Key | Does |
|---|---|
| left, right, or 1 to 9 | change the tab |
| up, down, or k, j | move the cursor on Projects, Sessions and the sessions of a project |
| Enter | open the project under the cursor as `ccs stat project` shows it, or the session as `ccs stat session` does |
| Esc | go back |
| PgUp, PgDn, Home, End | scroll |
| q | quit |

It takes the common flags, and `--metric` and `--no-advice` as the main screen does; with `--theme light` the window
is light. `--width` and `--color` do not apply, and `--json` and `--csv` belong to the other commands. It needs a
terminal: in a pipe it says so and exits 1.

The window is drawn by [Textual](https://github.com/Textualize/textual), which the other commands do not need, so it
comes with an extra, `tui`. Install ccs with it:

```bash
uv tool install --force 'claude-code-sessions-cli[tui] @ https://github.com/linnykoleh/claude-code-sessions/archive/refs/heads/main.tar.gz'
```

Without it, `ccs stat tui` prints this line and exits 1. `ccs stat update` and the install script install ccs without
the extra, so run the line again after an update.

## /ccstat in Claude Code

`ccs stat claude-command install` adds `/ccstat` to Claude Code. In a session, `/ccstat` shows the main screen and
`/ccstat COMMAND [flags]` any other, such as `/ccstat projects --period 7d` or `/ccstat session 3f2a`. What it prints
is shown to you alone and never sent to the model, so it costs no tokens. Claude cannot read it either: to have Claude
reason about your numbers, ask it to run `ccs stat` itself. Like the output of `/cost`, it stays in the session's
transcript.

```bash
ccs stat claude-command install     # add /ccstat
ccs stat claude-command             # or ccs stat claude-command status: whether it is there and which ccs stat it runs
ccs stat claude-command uninstall   # take it away
```

Sessions that start after the install have `/ccstat`; in a session that is already open, run `/reload-plugins` once.
It draws for the width of the transcript, in ccs stat's colours when the session is on a terminal alone, and without
colour under `NO_COLOR` or when the desktop app or a phone shows the session. In a light terminal, type
`/ccstat --theme light`.

`/ccstat` is a small Claude Code plugin of function hooks. Install writes its three files to `skills/ccstat/` in
Claude Code's folder (`~/.claude` or `$CLAUDE_CONFIG_DIR`), where Claude Code loads it by itself as
`ccstat@skills-dir`: `.claude-plugin/plugin.json`, `hooks/hooks.json` and `hooks/register.ts`. It changes no setting.
The first line of `register.ts` says that ccs stat wrote it: install rewrites only such a plugin, uninstall removes only
those three files and the folders they leave empty, and neither touches a `skills/ccstat` folder that ccs stat did not
write. To turn `/ccstat` off and keep it, run `claude plugin disable ccstat@skills-dir`.

The plugin runs the ccs that installed it, as `<its Python> -P -m ccs stat`, so Claude Code's PATH does not matter;
after `ccs stat update`, or when ccs has moved, `ccs stat claude-command` says whether to install it again.
Plugin function hooks are an early-access part of Claude Code that may change between releases; `/ccstat` was tested
with Claude Code 2.1.334.

## /insights and narrate

The verdict comes from rules and spends no tokens. Two commands add what a model makes of your work: one shows what
Claude Code's `/insights` judged, the other asks Claude for a short read of your numbers.

`ccs stat habits --insights` adds how `/insights` judged the period's sessions: how many of them it judged
(`/insights judged 21 of 43 sessions`), the share fully or mostly achieved, and the count of each outcome, level of
helpfulness and of satisfaction, kind of session, primary success and kind of friction. `/insights` keeps its
judgement of each session in `usage-data/facets/` in Claude Code's folder. ccs stat reads only these fields, whose
values come from a fixed list (any other value counts as `other`), and never the free text beside them: the goal, the
summary, the detail of the friction and the instructions to Claude. They are a model's estimates, and only the
sessions you ran `/insights` on have them: a run judges at most 200 sessions it has not judged before, and Claude Code
deletes the judgements with the transcripts. `--json` adds them as `"insights"` and `--compact` shows them in one
line. Nothing is sent anywhere.

`ccs stat narrate` asks Claude for three short paragraphs on the period, 200 words at most: what it looked like, what
went well, and up to three changes worth making, each with its number.

```bash
ccs stat narrate --dry-run     # print exactly what would be sent, and send nothing
ccs stat narrate --period 7d   # send it, and show Claude's answer
```

It runs Claude Code's own `claude -p`, so it uses your Claude Code login and your plan, as `/insights` does, and
counts toward your usage like any other request; `--max-budget-usd 0.10` caps a call at $0.10 API-equivalent. What
ccs stat sends is its system prompt, [`narrate_prompt.txt`](../src/ccs/stat/commands/narrate_prompt.txt), and the JSON that
`--dry-run` prints, byte for byte: a few kilobytes of aggregates.

| Key | What |
|---|---|
| `schema_version` | the version of this layout, 1 |
| `period` | the first and the last day, the days, the days with data and the active days |
| `filtered_by` | which of `--project` and `--model` narrowed the data, never their values |
| `totals` | the cost and the cost per active day, sessions, prompts, your active hours and Claude's, tokens by kind and the share of cache reads, lines added and removed, files changed |
| `previous_period` | its cost and sessions, when the transcripts cover all of it |
| `cost_by_agent`, `cost_by_model`, `cost_by_effort` | the shares of the cost as `ccs stat models` splits them; a model the price table does not know is `other` |
| `projects`, `projects_total` | the 10 costliest projects as `P1`, `P2`…, each with its share of the cost, sessions, lines and files; and how many projects there are |
| `verdict`, `trend` | each dimension's status, and its trend against the previous period |
| `checks`, `info` | each check's id, title, status, figure, target and share of usage, never its advice, which can name an MCP server or a hook; the figures F1 and F2 |
| `insights` | the counts of `ccs stat habits --insights`, when `/insights` judged some of the period's sessions |

No project name, path, session title, branch, prompt, command, file, tool, MCP server, skill or agent type is in it,
so `--anonymize` changes nothing. The call runs in `narrate/` in ccs stat's cache folder, away from your projects'
`CLAUDE.md` and settings, with the JSON on stdin:

```
claude -p --safe-mode --no-session-persistence --tools "" --strict-mcp-config --disable-slash-commands
  --model sonnet --effort low --max-budget-usd 0.10 --output-format json
  --system-prompt "<the text of narrate_prompt.txt>"
```

`--safe-mode` starts Claude Code with your customizations off, as its help says: your `CLAUDE.md`, skills, plugins,
hooks and MCP servers. Your organization's managed (policy) settings and the hooks of managed plugins still apply, as
to any call of Claude Code. `--no-session-persistence` keeps the call out of your sessions, so ccs stat never counts it,
and with `--tools ""` Claude has no tool.

The answer is kept in the same folder under a hash of the call and the JSON, so the same numbers are never sent
twice: the next run shows it and says `nothing was sent this time`. Delete the folder to ask again. `--json` prints
the answer with its cost and time. narrate needs Claude Code's `claude` on PATH (its flags were checked against
Claude Code 2.1.334); without it, narrate says so and exits 1. A period without data is not sent.

## How the numbers are computed

- **Where they come from.** Claude Code keeps each session as `~/.claude/projects/<project>/<session>.jsonl`, its
  subagents under `<session>/subagents/` and its workflow agents under `<session>/subagents/workflows/`. `ccs stat`
  reads all of them, because agents can do most of the work: in the author's data they spent about 75 % of the cost.
  A resumed or forked session links to agent files of the session it came from; those links are skipped, so nothing
  counts twice.
- **Each response once.** Claude Code writes every part of a response (thinking, text, each tool call) as a line of
  its own and repeats the response's token counts on each, so adding up lines counts tokens two or three times.
  `ccs stat` keeps each response once by its `message.id`, across all files, taking the line with the most output
  tokens.
- **Cost** is what the tokens would cost at Anthropic's list prices: **API-equivalent at list price**. On a
  subscription it is not what you pay; it measures how much you used. Each response is priced at its model's own
  five rates: input, output, cache reads, and cache writes for 5 minutes and for 1 hour (mostly 1.25 and 2 times the
  input price). Cache reads cost 0.05 of the input price on Opus 5.5 and Sonnet 5.5, 0.025 on Fable and Mythos 5.1
  and 5.2, and 0.1 on most others, so every rate of every model is kept in
  [`prices.json`](../src/ccs/stat/pricing/prices.json) (`ccs stat prices` shows them). Fast mode, long-prompt rates,
  inference in the US (1.1 times) and web searches ($0.01 each) are priced too.
- **Unknown models.** A model that is not in the price table still counts its tokens; the cost becomes a lower bound,
  shown with a plus, such as `$12.34+`. [`ccs stat prices update`](#newer-prices) may find its price.
- **Against Claude Code's own figure.** For the same tokens these rates give exactly the dollars that Claude Code
  records for a session. But some calls, such as Claude Code's background calls to Haiku, never reach the
  transcripts: in the author's data the transcripts hold about 97 % of what Claude Code counted, so expect `ccs stat` a
  few percent below `/usage`. `ccs stat verify` compares the two for each session.
- **Lines added and removed** are counted as Claude Code counts them in its own records: the lines of each Edit,
  Write, MultiEdit and NotebookEdit, by the session and its agents, and every line of a file Claude creates, where a
  final newline adds one more. Checked against Claude Code's own count, the totals agree exactly in 242 of 252
  sessions. Changes made through Bash (`sed`, `git checkout`) and your own edits are not in the transcripts, so they
  do not count.
- **Context** is what a response of the main thread read: its input, cache reads and cache writes, as a share of the
  model's context window. A session's peak is its fullest response; a subagent's context is its own.
- **Days** are your local days (or those of `--tz`), daylight saving time included; a session over midnight counts in
  both days. Active time adds up the time between prompts, responses and tool results, counting a pause as 5 minutes
  at most. Claude's time is the union of the turns Claude worked on, in every session, so turns that ran side by
  side count once.
- **Limit hits.** A request refused with 429 because the 5-hour or weekly window was full leaves an error in the
  transcript; `ccs stat limits` counts them by window, and check L1 grades them. A 5-hour block starts on the full UTC
  hour of the first response after the last block ended, as ccusage counts them.
- **No data is not zero.** Claude Code deletes transcripts older than `cleanupPeriodDays` (30 days by default).
  `ccs stat` fills the days before your oldest transcript with the prompts in `~/.claude/history.jsonl`, which Claude
  Code keeps until you delete it, so the calendars reach further back; those days have prompts but no tokens or cost.
  A day that no source covers is never counted as zero: in a calendar it is blank and `·` is a day without
  activity, in a sparkline it is a space and `▁` is zero, and a trend says `n/a` when transcripts do not cover the
  previous period.

## Newer prices

The price table inside `ccs stat` is dated: `ccs stat prices` shows the day its rates were taken from Anthropic's
pricing page. A model that comes out later has no price in it, so its cost is a lower bound (`$12.34+`) until a newer
ccs knows it, or until you run:

```bash
ccs stat prices update          # fetch LiteLLM's price list and keep its Claude models
ccs stat prices update --json   # the same, printed as JSON: fetched, cache, added, changed, unchanged
```

It downloads one file, [LiteLLM](https://github.com/BerriAI/litellm)'s `model_prices_and_context_window.json` from
raw.githubusercontent.com, with a 30-second timeout, keeps its first-party Claude rows and checks them: five rates
above zero for each model, and a cache read below the input. It saves them as `prices-litellm.json` in ccs stat's cache
folder (`$XDG_CACHE_HOME/ccstat`, else `~/.cache/ccstat`) and prints how many models it added and changed against the
shipped table. A failed download, or a list that fails the checks, saves nothing and leaves the file as it was.
`CCSTAT_OFFLINE=1` stops the command before it connects.

From then on, every command prices with the shipped table and that file on top. A model the table lacks is added; for
a model it has, the file's rates count only when the file is newer than the table. Fast-mode rates, the US multiplier
and web searches stay as the table has them. When the file adds or changes a price, `ccs stat prices` dates the table
by the later of the two days and `ccs stat prices --json` lists the file among the sources. A file that cannot be read
or fails the checks is ignored with a line of warning, and deleting it undoes the update.

## Limits history

Claude Code tells only the status line how full your 5-hour and weekly windows are (`rate_limits` in the JSON it
passes to the status line command), and stores that nowhere. `ccs stat record` keeps a line of numbers from that JSON
in `~/.local/share/ccstat/statusline/YYYY-MM.jsonl`, and `ccs stat limits` draws the windows from those lines, from the
day you connect it.

Point the `statusLine` command in `~/.claude/settings.json` at a script that hands the JSON to `ccs stat record` in the
background and then to the status line you have:

```bash
#!/bin/bash
# ~/.claude/statusline.sh
input=$(cat)
printf '%s' "$input" | ccs stat record >/dev/null 2>&1 &
printf '%s' "$input" | your-status-line-command   # or leave this line out to show nothing
```

```json
{ "statusLine": { "type": "command", "command": "~/.claude/statusline.sh" } }
```

Make the script executable (`chmod +x ~/.claude/statusline.sh`). If your status line already is a script that reads
the JSON from stdin, add the first two commands at its top and let the rest read `"$input"`.

`ccs stat record` keeps only numbers and ids (no paths), writes at most one line per session a minute unless a
percentage changed, prints nothing and always exits 0, so it never breaks the status line. The windows fill in only
when Claude Code sends `rate_limits`, which its docs say it does for Pro, Max and Ultra subscribers. Without them,
`ccs stat limits` still shows the refused requests and the 5-hour blocks, and says it has no percentages.

## Privacy

- `ccs stat` reads Claude Code's folder (`~/.claude` or `$CLAUDE_CONFIG_DIR`) and writes to it only when you run
  `ccs stat claude-command install`, which writes the three files of [`/ccstat`](#ccstat-in-claude-code) in
  `skills/ccstat/`, or `uninstall`, which removes them. It does not open `*.key` files, `shell-snapshots/` or
  `paste-cache/`, and skips the transcript lines that hold your last prompt or account ids without decoding them.
  Check B3 counts the lines of `CLAUDE.md` and `AGENTS.md` in the folders your sessions began in and keeps nothing
  else of them, and `ccs stat habits --insights` reads only the fields of `/insights`' judgements that take a value from
  a fixed list, never their text.
- Its archive holds numbers, times, ids, the names of models, tools, MCP servers, skills and slash commands, project
  folders, the paths of changed files, session titles and the `repo#number` of pull requests. It never keeps the text
  of your prompts, Claude's replies, commands or files. Only you can read it: `ccs stat` makes its data folder
  (`~/.local/share/ccstat` or `$CCSTAT_DATA_DIR`) with mode 700, and the archive, its lock, the status-line snapshots
  and the page of `ccs stat html` with mode 600, whatever your umask.
- `ccs stat` sends nothing from your computer unless you run one of three commands, and there is no telemetry:
  - `ccs stat update` downloads the new version of ccs with uv;
  - `ccs stat prices update` downloads one public file, LiteLLM's price list, and sends nothing about you or your
    computer but a generic User-Agent, `ccs/<version>` ([Newer prices](#newer-prices));
  - `ccs stat narrate` sends Claude, through your own Claude Code, the aggregates that `ccs stat narrate --dry-run`
    prints, with your projects as P1, P2… and no name, path, title, prompt or file
    ([/insights and narrate](#insights-and-narrate)).
- The page that `ccs stat html` writes loads nothing, so opening it sends nothing, but it holds your project names and
  session titles unless you make it with `--anonymize`, and session ids either way.
- `--anonymize` replaces project names, paths and session titles, on the screens, on the HTML page and in `--json`
  and `--csv`.

## Environment variables

All optional:

| Variable | Default | Meaning |
|---|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` | where Claude Code keeps its data; each folder gets its own archive |
| `CCSTAT_DATA_DIR` | `$XDG_DATA_HOME/ccstat`, else `~/.local/share/ccstat` | the archive (`archive-<id>.db`) and the status-line snapshots (`statusline/`) |
| `XDG_CACHE_HOME` | `~/.cache` | ccs stat's cache folder is `$XDG_CACHE_HOME/ccstat`: the page of `ccs stat html` by default, the price cache (`prices-litellm.json`) and narrate's answers (`narrate/`) |
| `CCSTAT_MUTE` | unset | checks to turn off, separated by commas: `A3,D1` |
| `CCS_REPO` | the `main` tarball on GitHub | where `install.sh` and `ccs stat update` install ccs from: a URL, a tarball or a clone |
| `CCSTAT_OFFLINE` | unset | any value but empty, `0`, `false`, `no` or `off` stops `ccs stat prices update` before it connects |
| `TZ` | the system's time zone | the zone days are counted in, unless `--tz` is given |
| `NO_COLOR` | unset | any value turns colours off, unless `--color always` |
| `FORCE_COLOR` | unset | colours even into a pipe |
| `COLORFGBG` | unset | set by some terminals; a light background picks the light theme with `--theme auto`, and without it `ccs stat` asks the terminal ([Colours](#colours)) |
| `COLORTERM`, `TERM` | set by the terminal | how many colours to draw: 24-bit, 256 or 16 ([Colours](#colours)) |
| `SSH_CONNECTION`, `SSH_TTY` | set over SSH | `ccs stat` does not ask the terminal for its background ([Colours](#colours)) |
| `COLUMNS` | the terminal's width; 80 in a pipe | the width to draw for, when `--width` is not given |
| `CCSTAT_NOW` | the current time | an ISO 8601 time to show the screens at, for demos |
| `CCSTAT_DEBUG` | unset | `1` shows the full traceback of an error |

## Keep more history

Claude Code deletes transcripts older than 30 days by default. To keep a year of them, add this to
`~/.claude/settings.json`; transcripts take room, about 45 MB a day in the author's data:

```json
{ "cleanupPeriodDays": 365 }
```

`ccs stat`'s archive keeps what it read from a transcript after Claude Code deletes it, so run `ccs stat` at least once
in each cleanup period. Or let Claude Code run `ccs stat sync` at the end of every session, with this hook in
`~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionEnd": [
      { "hooks": [{ "type": "command", "command": "ccs stat sync" }] }
    ]
  }
}
```

`ccs stat sync` reads only what changed and prints nothing. When another `ccs stat` is updating the archive, it waits two
seconds at most, then leaves it, so it never holds Claude Code up. Use the full path, `~/.local/bin/ccs stat sync`, if
`ccs` is not on the PATH that Claude Code sees.

## Uninstall

[Uninstalling ccs](../README.md#uninstall) removes `ccs stat` with it, and its cache folder with the price cache,
narrate's answers and the page `ccs stat html` writes there. It keeps the archive of your statistics in
`~/.local/share/ccstat`, so installing again starts with your history; `--uninstall --purge` deletes the archive and
the status-line snapshots too. If you added the status line script or the hook, remove them from
`~/.claude/settings.json` yourself. If you added `/ccstat`, run `ccs stat claude-command uninstall` first: removing ccs
leaves its three files in Claude Code's folder.

## Troubleshooting

- **"No Claude Code data found".** `ccs stat` reads `~/.claude/projects`. If Claude Code keeps its data elsewhere,
  point `CLAUDE_CONFIG_DIR` at that folder.
- **Old days have prompts but no cost.** Claude Code already deleted their transcripts; see
  [Keep more history](#keep-more-history).
- **A cost ends with `+`.** A model in your data is not in the price table, so the cost is a lower bound. A newer ccs
  may know it (`ccs stat update`), or LiteLLM's price list may: `ccs stat prices update`
  ([Newer prices](#newer-prices)).
- **"ignoring the price cache".** The file that `ccs stat prices update` saved cannot be read or fails the checks, so
  the prices shipped with `ccs stat` are used. Run `ccs stat prices update` again, or delete the file the line names.
- **`ccs stat limits` has no percentages.** Connect the status line ([Limits history](#limits-history)); with an API
  key Claude Code sends none.
- **"another ccs stat is updating the archive; reading it as it is".** A sync, perhaps the hook's, is running; the
  screen shows the archive as it was, and the next run catches up.
- **A warning that the archive was set aside.** The archive was damaged. `ccs stat` kept it as
  `archive-<id>.db.corrupt-<time>` beside a new one, and fills the new one from the transcripts still on disk.
- **`ccs stat update` says uv is not on PATH, or that uv does not run.** Run the install command; it installs uv too.
- **The colours suit the other background.** Your terminal neither sets `COLORFGBG` nor answers the question about
  its background, or you work over SSH, where `ccs stat` does not ask: pass `--theme light` (or `dark`), or set
  `COLORFGBG='0;15'` for a light background.
- **`ccs stat tui` says it needs Textual.** Install ccs with the `tui` extra
  ([Interactive window](#interactive-window)). `ccs stat update` installs it without the extra, so run that line again
  after an update.
- **`/ccstat` is missing in a session.** A session that was open before `ccs stat claude-command install` needs
  `/reload-plugins` once. `ccs stat claude-command` says whether `/ccstat` is installed and which `ccs stat` it runs.
- **`ccs stat narrate` says `claude` is not on PATH.** narrate runs Claude Code's `claude` command, so it needs it on
  PATH; `ccs stat narrate --dry-run` shows what it would send without it.

## Development

[Development](../README.md#development) in the README has the commands for the tests and the lint. Beside them, for
the statistics:

```bash
uv run ccs stat                                            # run from the checkout
uv run python demo/stat/make_demo.py /tmp/ccstat-demo      # made-up data, then:
CLAUDE_CONFIG_DIR=/tmp/ccstat-demo CCSTAT_DATA_DIR=/tmp/ccstat-demo-data uv run ccs stat
uv run python demo/stat/render_svg.py    # draw the screenshots, demo/stat/*.svg, again
uv run python demo/stat/record_gif.py    # record demo/stat/ccs-stat.svg and .gif again (tmux; the GIF: ffmpeg, Chrome)
python3 scripts/privacy_check.py         # before a push: nothing private in the files git tracks
uv run python scripts/check_prices.py    # prices.json against Anthropic's pricing page
```

The code is in `src/ccs/stat/`: `ingest/` reads the transcripts and Claude Code's other files into the archive,
`pricing/` holds the price table, `metrics/` computes the numbers and the checks, `render/` draws the screens and
the HTML page, `tui/` the interactive window, and `commands/` has one module per command. Its tests are in
`tests/stat/`; they build their Claude Code folders from `tests/stat/builders.py` and never read yours.
`tests/stat/claude_command.test.ts` tests the module of `/ccstat` under `claude plugin test`: pytest runs it when
`claude` (Claude Code 2.1.334 or later) is on PATH and skips it otherwise. ruff checks this code alone.

`scripts/privacy_check.py` reports, by file and line, the home folder of your computer, the names of the folders you
ran Claude Code in (read from your transcripts when it runs, never printed), e-mail addresses, UUIDs and control
characters in the files git tracks, and exits 1 when it finds any.

`scripts/check_prices.py` downloads the official pricing page and compares the shipped `prices.json` with it: it
exits 1 and lists the rates that differ and the models the table lacks, or 2 when the page has changed shape;
`--page FILE` reads a saved copy of the page instead.

## Similar tools

- [ccusage](https://github.com/ccusage/ccusage): daily, monthly, session and 5-hour block reports of tokens and cost,
  for Claude Code and other coding agents.
- [ccstat on npm](https://github.com/ktny/ccstat): a different tool, a timeline of Claude Code activity. `ccs stat`
  was named ccstat too, before it joined ccs.
- [Claude Code Usage Monitor](https://github.com/Maciek-roboblog/Claude-Code-Usage-Monitor): a live view of the
  current 5-hour window, with burn rate and forecasts.
- Built into Claude Code: `/usage` shows the session's cost and, on a subscription, your usage by skill, subagent,
  plugin and MCP server over the last 24 hours or 7 days, with a Stats tab of activity and streaks; `/insights` has
  the model write a report about how you work, which spends tokens, and `ccs stat habits --insights` shows how it
  judged your sessions.
