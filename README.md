# ccstat — Claude Code statistics

`ccstat` shows how you use [Claude Code](https://docs.anthropic.com/en/docs/claude-code), in the terminal: what it
costs by project, session, model and day, how full the context gets, how many lines Claude changed, how close you run
to your plan's limits, and which habits cost you the most. It reads Claude Code's own files on your computer, keeps an
archive of the numbers (never the text) that outlives Claude Code's cleanup of old sessions, and judges your habits by
rules, without spending a token.

![ccstat in a terminal: the main screen with the cost, sessions, tokens, code, context and active days of the last 30 days, the cost per day, a year of activity, the top projects, models, limits and the verdict of the habit checks; then ccstat habits with strengths and opportunities, ccstat code with lines added and removed per day, ccstat context, ccstat time with a calendar of the year, and ccstat models](demo/ccstat.svg)

## Install

One command, on macOS or Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-stats/main/install.sh | bash
```

The computer needs only `curl` and Claude Code: no Python, git, Homebrew or administrator rights. The script installs
what is missing and then the `ccstat` command:

| What | Why | How |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | installs and runs `ccstat` in its own environment | `mise use -g uv`, else Homebrew, else uv's own installer into `~/.local/bin` |
| Python | runs `ccstat` (3.11 or later) | downloaded by uv for `ccstat` alone; a Python already on the computer is not used |
| `ccstat` | this tool, with [rich](https://github.com/Textualize/rich) to draw | `uv tool install` from the `main` branch on GitHub |

It prints what it did, for example `Installed ccstat 0.2.0`. When `~/.local/bin` is not on your PATH yet, the script
adds it in your shell's profile (`uv tool update-shell`) and asks you to open a new terminal.

On Ubuntu and Debian `curl` may be missing: `sudo apt install curl`.

Already have uv? Install directly:

```bash
uv tool install https://github.com/linnykoleh/claude-code-stats/archive/refs/heads/main.tar.gz
```

From a clone:

```bash
git clone https://github.com/linnykoleh/claude-code-stats.git
cd claude-code-stats
./install.sh          # or: mise run install
```

## Upgrade

```bash
ccstat update
```

`ccstat update` installs the latest version over yours with uv and says what changed: `Upgraded ccstat 0.1.0 -> 0.2.0`,
or `ccstat 0.1.0 reinstalled (already the latest version)`. Running the install command again does the same, and so
does uv itself:

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-stats/main/install.sh | bash
# or: uv tool upgrade ccstat
# or, in a clone: git pull && ./install.sh
```

`uv tool upgrade ccstat` fetches the tarball again even though `ccstat` was installed from a URL: uv asks GitHub
whether it changed (by its ETag), installs the new one when the `main` branch has moved, and says `Nothing to upgrade`
when it has not. This was checked with uv 0.13.6 against a local server that answers as GitHub does, and with a
`file://` tarball. `ccstat --version` shows the version you have.

## Usage

```bash
ccstat                             # the last 30 days at a glance, and a year of activity
ccstat --period 90d --project api  # 90 days of the projects whose path contains "api"
ccstat habits                      # which habits cost you the most, and what to do
ccstat projects                    # a table of projects
ccstat project payments            # one project in detail
ccstat sessions --sort ctx         # the sessions that filled the context most
ccstat session 3f2a                # one session in detail, by the first characters of its id
ccstat code                        # lines added and removed per day
ccstat weekly --breakdown          # tokens and cost per week, and each model's cost
ccstat time --metric cost          # a calendar of the year by cost
ccstat limits                      # the 5-hour and weekly windows
ccstat sessions --json             # the same numbers, for a script
```

| Command | Shows |
|---|---|
| `ccstat` | the main screen: tiles with trends against the previous period (cost, sessions and prompts, tokens, code, context, active days), cost per day, a calendar of the last 12 months, the top projects, models, spend by kind of token, the limits and the [verdict](#the-verdict) |
| `ccstat habits` | the [habit checks](#the-verdict) in four dimensions: the verdict, up to three strengths and three opportunities with what to do and the share of your usage each is about, the trend against the previous period, and every check in detail with its docs page |
| `ccstat projects` | each project: cost and share, sessions, cost per session, context, lines added and removed, files changed, cost in each of the last 12 weeks |
| `ccstat project NAME` | one project in detail, found by its name or part of it: cost, sessions, tokens, code and context, its cost per day, its costliest sessions, models, tools and the habit checks on it alone |
| `ccstat sessions` | the top 20 sessions by cost: start, project, title, model, time, prompts, cost, peak context, lines, and the share that subagents and workflows spent |
| `ccstat session ID` | one session in detail, found by the first characters of its id: cost per hour, tokens by kind, the main thread, subagents and workflows apart, tools, edits, compactions, and its cost against Claude Code's own |
| `ccstat code` | lines added and removed per day as bars on both sides of one axis, by project and by kind of agent, files created and edited, commits, pushes, pull requests, web pages fetched and the cost per 100 lines |
| `ccstat context` | the sessions' peak context in bins of their model's window, turns over 200K and 400K, compactions, each project's base context, cache hits of the main thread and the agents, and the cache rebuilt after breaks with its cost |
| `ccstat tools` | tool calls with their errors and denials, MCP servers, skills, subagent types, and workflow runs with their agents, tokens and cost |
| `ccstat models` | each model's cost, share and tokens, and its cost by kind of agent (main thread, subagents, workflows) and by effort |
| `ccstat daily`, `weekly`, `monthly` | a table of each day, week or month with its tokens by kind and its cost: the last 30 days, 12 weeks or 12 months |
| `ccstat time` | a calendar of the last 12 months, prompts by weekday and hour, active days, streaks, the most active day, and the time Claude worked beside your active time |
| `ccstat limits` | how full the 5-hour and weekly windows ran each day, the requests refused because a window was full, and the 5-hour blocks with tokens, cost and burn rate |
| `ccstat verify` | each session's cost and lines against what Claude Code recorded itself, the spread of the ratios with the sessions far below it flagged, and a check against [ccusage](https://github.com/ccusage/ccusage) when it is installed |
| `ccstat prices` | the price table behind every dollar figure |
| `ccstat record` | keeps a snapshot of the status line's JSON, read from stdin ([Limits history](#limits-history)) |
| `ccstat sync` | brings the archive up to date and prints nothing, for a hook ([Keep more history](#keep-more-history)) |
| `ccstat update` | installs the latest `ccstat` ([Upgrade](#upgrade)) |

Every command takes these flags:

| Flag | Meaning |
|---|---|
| `--period 7d\|30d\|90d\|ytd\|all` | the period; 30 days by default |
| `--since`, `--until YYYY-MM-DD` | the first and the last day, both included |
| `--project NAME` | only the projects named NAME or whose path contains it |
| `--model MODEL` | only a model id or a family: `opus`, `sonnet`, `haiku`… |
| `--json`, `--csv` | the screen's numbers as JSON, or its table as CSV (every screen but the main one and `prices`) |
| `--compact` | fit a terminal of 24 rows |
| `--anonymize` | show project-a, project-b… and session-a… in place of project names, paths and titles, for screenshots |
| `--tz ZONE` | count days in this time zone, such as `Europe/Kyiv`, not the system's |
| `--color auto\|always\|never`, `--theme auto\|dark\|light`, `--width N` | how it is drawn ([Colours](#colours)) |
| `--refresh` | read every transcript again |

`ccstat` and `ccstat time` take `--metric prompts|sessions|cost|tokens|hours|lines` for the calendar, and
`ccstat time` takes `--year 2026`. `ccstat projects` and `ccstat sessions` take `--sort` and `--top N`, `ccstat verify`
takes `--top N` and `--no-ccusage`, and `ccstat daily`, `weekly` and `monthly` take `--breakdown` for each model's
cost under each row. `--no-advice` leaves the verdict out of the main screen and of `ccstat project`, and the
strengths, opportunities and advice out of `ccstat habits`. `ccstat COMMAND --help` lists everything.

The first run reads all your transcripts, a few seconds for a few GB; after that, only the files that changed.

### Colours

`--theme auto`, the default, picks the dark or the light theme by your terminal's background: by `COLORFGBG` when
the terminal sets it, else by the colour the terminal answers when asked (OSC 11, waiting 100 ms at most, and only
when the output is a terminal). With no answer it takes the dark theme; `--theme light` or `--theme dark` decides.
Over SSH (`SSH_CONNECTION` or `SSH_TTY` set) it does not ask, because the answer could arrive after the 100 ms and
land on your prompt, so there it takes the dark theme unless `COLORFGBG` or `--theme` says otherwise. Text keeps your
terminal's own colour, so only the marks change with the theme.

Colours are 24-bit when `COLORTERM` is `truecolor` or `24bit`, 256 when `TERM` ends in `256color` or `kitty`, and
else the 16 standard ones. In 16 colours the four blues of a calendar would look alike, so the calendars draw their
levels by how much of the cell they fill, `· ░ ▒ ▓ █`. A status always carries its word (`✓ GOOD`, `▲ WATCH`,
`✗ FIX`, `· N/A`), whatever colour the terminal makes of it.

### The verdict

The main screen grades four sides of how you work, each by the worst of its checks: limits, quality, autonomy and
spend. It shows the problems worth acting on first, each with a figure and what to do, then your strengths. A problem
is shown when it is about a tenth of your usage or more, as `/usage` advises, or when the failure it counts happened
five times. `ccstat habits` shows the whole report: up to three strengths and three opportunities, each side against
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

`ccstat habits` also shows two figures for information, never graded: F1, the rhythm of your work (active days, the
longest streak, the busiest hour, weekends), and F2, the share of your active time with two sessions or more at once.
The thresholds, texts and links are in [`checks.toml`](src/ccstat/metrics/checks.toml). To turn checks or figures
off, list them in `CCSTAT_MUTE`, as in `CCSTAT_MUTE=A3,D1 ccstat`.

## Screens

The screens fit terminals from 60 columns up, and `--compact` fits 24 rows. These are drawn from made-up data
([`demo/render_svg.py`](demo/render_svg.py)); the animation at the top is recorded from the same data in a terminal
([`demo/record_gif.py`](demo/record_gif.py)), also as a [GIF](demo/ccstat.gif).

`ccstat`: the last 30 days at a glance.

![ccstat: tiles with the cost, sessions, tokens, code, context and active days of the last 30 days, the cost per day, a year of activity, the top projects, models, spend by kind of token, the limits and the verdict of the habit checks](demo/overview.svg)

`ccstat habits`: the verdict, strengths, opportunities and every check.

![ccstat habits: the verdict in four dimensions, three strengths, three opportunities with what to do and the docs page, the trend against the previous period, the 15 checks in detail and two figures for information](demo/habits.svg)

`ccstat projects`: what each project cost and what was done in it.

![ccstat projects: a table of projects with cost, share, sessions, cost per session, context, lines added and removed, files and a 12-week trend](demo/projects.svg)

`ccstat project payments`: one project in detail.

![ccstat project payments: the payments-api project's cost and share, sessions, tokens, code and context, its cost per day, its costliest sessions with their ids, its models and tools, and the verdict of the habit checks on it alone](demo/project.svg)

`ccstat sessions`: the sessions that cost the most.

![ccstat sessions: the top 20 sessions by cost with start, project, title, model, time, prompts, cost, context, lines and the share of agents](demo/sessions.svg)

`ccstat session ID`: one session in detail, here the first that `ccstat sessions` lists.

![ccstat session: the costliest session of the month with its id, time, cost, tokens, context and code, its cost and lines against Claude Code's own record, its cost per hour, the main thread and its subagent apart, its spend by kind of token and its tool calls](demo/session.svg)

`ccstat code`: the lines Claude added and removed.

![ccstat code: lines added and removed per day as bars on both sides of one axis, the share of the main thread, subagents and workflows, commits, pushes and pull requests, web pages fetched, and lines by project](demo/code.svg)

`ccstat context`: how full the context ran and how well the cache held.

![ccstat context: turns, long turns, compactions, cache hits and rebuilds after breaks, the sessions' peak context in bins of 10 % of the window, and each project's base context](demo/context.svg)

`ccstat tools`: tool calls, their errors, MCP servers, agents and workflows.

![ccstat tools: calls, errors, error rate and denials per tool and per MCP server, skills, subagent types, and workflow runs with their agents, tokens and cost](demo/tools.svg)

`ccstat models`: what each model cost, by kind of agent and by effort.

![ccstat models: each model's cost, share, tokens and split between the main thread, subagents and workflows, then each model's cost by effort](demo/models.svg)

`ccstat daily`: tokens and cost per day (`weekly` and `monthly` per week and month).

![ccstat daily: a table of the last 30 days with input, output, cache write, cache read and total tokens and the cost of each day, and the total](demo/daily.svg)

`ccstat time`: a calendar of the year, prompts by weekday and hour, streaks.

![ccstat time: active days, streaks, the most active day and the time Claude worked; a calendar of the last 12 months, blank before the data starts; prompts by weekday and hour](demo/time.svg)

`ccstat limits`: the 5-hour and weekly windows, refused requests and 5-hour blocks.

![ccstat limits: the highest use of the 5-hour and weekly windows each day, the requests refused because a window was full, and the newest 5-hour blocks with tokens, cost and burn rate](demo/limits.svg)

`ccstat verify`: each session's cost and lines against what Claude Code recorded itself.

![ccstat verify: ccstat's cost as a share of Claude Code's own over 42 sessions, the median and spread of the ratios, the lines that match, the ratios in six bins, and the two sessions flagged below 0.85](demo/verify.svg)

## How the numbers are computed

- **Where they come from.** Claude Code keeps each session as `~/.claude/projects/<project>/<session>.jsonl`, its
  subagents under `<session>/subagents/` and its workflow agents under `<session>/subagents/workflows/`. `ccstat`
  reads all of them, because agents can do most of the work: in the author's data they spent about 75 % of the cost.
  A resumed or forked session links to agent files of the session it came from; those links are skipped, so nothing
  counts twice.
- **Each response once.** Claude Code writes every part of a response (thinking, text, each tool call) as a line of
  its own and repeats the response's token counts on each, so adding up lines counts tokens two or three times.
  `ccstat` keeps each response once by its `message.id`, across all files, taking the line with the most output
  tokens.
- **Cost** is what the tokens would cost at Anthropic's list prices: **API-equivalent at list price**. On a
  subscription it is not what you pay; it measures how much you used. Each response is priced at its model's own
  five rates: input, output, cache reads, and cache writes for 5 minutes and for 1 hour (mostly 1.25 and 2 times the
  input price). Cache reads cost 0.05 of the input price on Opus 5.5 and Sonnet 5.5, 0.025 on Fable and Mythos 5.1
  and 5.2, and 0.1 on most others, so every rate of every model is kept in
  [`prices.json`](src/ccstat/pricing/prices.json) (`ccstat prices` shows them). Fast mode, long-prompt rates,
  inference in the US (1.1 times) and web searches ($0.01 each) are priced too.
- **Unknown models.** A model that is not in the price table still counts its tokens; the cost becomes a lower bound,
  shown with a plus, such as `$12.34+`.
- **Against Claude Code's own figure.** For the same tokens these rates give exactly the dollars that Claude Code
  records for a session. But some calls, such as Claude Code's background calls to Haiku, never reach the
  transcripts: in the author's data the transcripts hold about 97 % of what Claude Code counted, so expect `ccstat` a
  few percent below `/usage`. `ccstat verify` compares the two for each session.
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
  transcript; `ccstat limits` counts them by window, and check L1 grades them. A 5-hour block starts on the full UTC
  hour of the first response after the last block ended, as ccusage counts them.
- **No data is not zero.** Claude Code deletes transcripts older than `cleanupPeriodDays` (30 days by default).
  `ccstat` fills the days before your oldest transcript with the prompts in `~/.claude/history.jsonl`, which Claude
  Code keeps until you delete it, so the calendars reach further back; those days have prompts but no tokens or cost.
  A day that no source covers is never counted as zero: in a calendar it is blank and `·` is a day without
  activity, in a sparkline it is a space and `▁` is zero, and a trend says `n/a` when transcripts do not cover the
  previous period.

## Limits history

Claude Code tells only the status line how full your 5-hour and weekly windows are (`rate_limits` in the JSON it
passes to the status line command), and stores that nowhere. `ccstat record` keeps a line of numbers from that JSON
in `~/.local/share/ccstat/statusline/YYYY-MM.jsonl`, and `ccstat limits` draws the windows from those lines, from the
day you connect it.

Point the `statusLine` command in `~/.claude/settings.json` at a script that hands the JSON to `ccstat record` in the
background and then to the status line you have:

```bash
#!/bin/bash
# ~/.claude/statusline.sh
input=$(cat)
printf '%s' "$input" | ccstat record >/dev/null 2>&1 &
printf '%s' "$input" | your-status-line-command   # or leave this line out to show nothing
```

```json
{ "statusLine": { "type": "command", "command": "~/.claude/statusline.sh" } }
```

Make the script executable (`chmod +x ~/.claude/statusline.sh`). If your status line already is a script that reads
the JSON from stdin, add the first two commands at its top and let the rest read `"$input"`.

`ccstat record` keeps only numbers and ids (no paths), writes at most one line per session a minute unless a
percentage changed, prints nothing and always exits 0, so it never breaks the status line. The windows fill in only
when Claude Code sends `rate_limits`, which its docs say it does for Pro, Max and Ultra subscribers. Without them,
`ccstat limits` still shows the refused requests and the 5-hour blocks, and says it has no percentages.

## Privacy

- `ccstat` reads Claude Code's folder (`~/.claude` or `$CLAUDE_CONFIG_DIR`) and never writes to it. It does not open
  `*.key` files, `shell-snapshots/` or `paste-cache/`, and skips the transcript lines that hold your last prompt or
  account ids without decoding them. Check B3 counts the lines of `CLAUDE.md` and `AGENTS.md` in the folders your
  sessions began in and keeps nothing else of them.
- Its archive holds numbers, times, ids, the names of models, tools, MCP servers, skills and slash commands, project
  folders, the paths of changed files, session titles and the `repo#number` of pull requests. It never keeps the text
  of your prompts, Claude's replies, commands or files.
- Nothing leaves your computer. Only `ccstat update` uses the network, to download the new version with uv. There is
  no telemetry; prices come from the table inside `ccstat`.
- `--anonymize` replaces project names, paths and session titles, on the screens and in `--json` and `--csv`.

## Environment variables

All optional:

| Variable | Default | Meaning |
|---|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` | where Claude Code keeps its data; each folder gets its own archive |
| `CCSTAT_DATA_DIR` | `$XDG_DATA_HOME/ccstat`, else `~/.local/share/ccstat` | the archive (`archive-<id>.db`) and the status-line snapshots (`statusline/`) |
| `CCSTAT_MUTE` | unset | checks to turn off, separated by commas: `A3,D1` |
| `CCSTAT_REPO` | the `main` tarball on GitHub | where `install.sh` and `ccstat update` install `ccstat` from: a URL, a tarball or a clone |
| `TZ` | the system's time zone | the zone days are counted in, unless `--tz` is given |
| `NO_COLOR` | unset | any value turns colours off, unless `--color always` |
| `FORCE_COLOR` | unset | colours even into a pipe |
| `COLORFGBG` | unset | set by some terminals; a light background picks the light theme with `--theme auto`, and without it `ccstat` asks the terminal ([Colours](#colours)) |
| `COLORTERM`, `TERM` | set by the terminal | how many colours to draw: 24-bit, 256 or 16 ([Colours](#colours)) |
| `SSH_CONNECTION`, `SSH_TTY` | set over SSH | `ccstat` does not ask the terminal for its background ([Colours](#colours)) |
| `COLUMNS` | the terminal's width; 80 in a pipe | the width to draw for, when `--width` is not given |
| `CCSTAT_NOW` | the current time | an ISO 8601 time to show the screens at, for demos |
| `CCSTAT_DEBUG` | unset | `1` shows the full traceback of an error |

## Keep more history

Claude Code deletes transcripts older than 30 days by default. To keep a year of them, add this to
`~/.claude/settings.json`; transcripts take room, about 45 MB a day in the author's data:

```json
{ "cleanupPeriodDays": 365 }
```

`ccstat`'s archive keeps what it read from a transcript after Claude Code deletes it, so run `ccstat` at least once
in each cleanup period. Or let Claude Code run `ccstat sync` at the end of every session, with this hook in
`~/.claude/settings.json`:

```json
{
  "hooks": {
    "SessionEnd": [
      { "hooks": [{ "type": "command", "command": "ccstat sync" }] }
    ]
  }
}
```

`ccstat sync` reads only what changed and prints nothing. When another `ccstat` is updating the archive, it waits two
seconds at most, then leaves it, so it never holds Claude Code up. Use the full path, `~/.local/bin/ccstat sync`, if
`ccstat` is not on the PATH that Claude Code sees.

## Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-stats/main/install.sh | bash -s -- --uninstall
# or: uv tool uninstall ccstat && rm -rf ~/.cache/ccstat
```

This removes the command and its cache and keeps the archive of your statistics in `~/.local/share/ccstat`, so
installing again starts with your history. To delete the archive and the status-line snapshots too, add `--purge`
(`bash -s -- --uninstall --purge`). uv stays installed. If you added the status line script or the hook, remove them
from `~/.claude/settings.json` yourself.

## Troubleshooting

- **`ccstat: command not found` after installing.** Open a new terminal: the script added `~/.local/bin` to PATH in
  your shell's profile, and a terminal opened before that does not see it. If it is still not found, run
  `uv tool update-shell` and open a new terminal.
- **"No Claude Code data found".** `ccstat` reads `~/.claude/projects`. If Claude Code keeps its data elsewhere,
  point `CLAUDE_CONFIG_DIR` at that folder.
- **Old days have prompts but no cost.** Claude Code already deleted their transcripts; see
  [Keep more history](#keep-more-history).
- **A cost ends with `+`.** A model in your data is not in the price table, so the cost is a lower bound. A newer
  `ccstat` may know it: `ccstat update`.
- **`ccstat limits` has no percentages.** Connect the status line ([Limits history](#limits-history)); with an API
  key Claude Code sends none.
- **"another ccstat is updating the archive; reading it as it is".** A sync, perhaps the hook's, is running; the
  screen shows the archive as it was, and the next run catches up.
- **A warning that the archive was set aside.** The archive was damaged. `ccstat` kept it as
  `archive-<id>.db.corrupt-<time>` beside a new one, and fills the new one from the transcripts still on disk.
- **`ccstat update` says uv is not on PATH, or that uv does not run.** Run the install command; it installs uv too.
- **The colours suit the other background.** Your terminal neither sets `COLORFGBG` nor answers the question about
  its background, or you work over SSH, where `ccstat` does not ask: pass `--theme light` (or `dark`), or set
  `COLORFGBG='0;15'` for a light background.

## Development

```bash
mise install                        # uv
mise run test                       # or: uv run --group dev pytest -q
mise run lint                       # or: uv run --group dev ruff check .
uv run ccstat                       # run from the checkout
uv run python demo/make_demo.py /tmp/ccstat-demo     # made-up data, then:
CLAUDE_CONFIG_DIR=/tmp/ccstat-demo CCSTAT_DATA_DIR=/tmp/ccstat-demo-data uv run ccstat
uv run python demo/render_svg.py    # draw the screenshots, demo/*.svg, again
uv run python demo/record_gif.py    # record demo/ccstat.svg and .gif again (tmux; the GIF: ffmpeg, Chrome)
python3 scripts/privacy_check.py    # before a push: nothing private in the files git tracks
```

The code is in `src/ccstat/`: `ingest/` reads the transcripts and Claude Code's other files into the archive,
`pricing/` holds the price table, `metrics/` computes the numbers and the checks, `render/` draws the screens and
`commands/` has one module per command. The tests build their Claude Code folders from `tests/builders.py` and
never read yours.

`scripts/privacy_check.py` reports, by file and line, the home folder of your computer, the names of the folders you
ran Claude Code in (read from your transcripts when it runs, never printed), e-mail addresses, UUIDs and control
characters in the files git tracks, and exits 1 when it finds any.

## Similar tools

- [ccusage](https://github.com/ccusage/ccusage): daily, monthly, session and 5-hour block reports of tokens and cost,
  for Claude Code and other coding agents.
- [ccstat on npm](https://github.com/ktny/ccstat): a different tool with the same name, a timeline of Claude Code
  activity. This `ccstat` installs from GitHub with uv.
- [Claude Code Usage Monitor](https://github.com/Maciek-roboblog/Claude-Code-Usage-Monitor): a live view of the
  current 5-hour window, with burn rate and forecasts.
- [ccs](https://github.com/linnykoleh/claude-code-sessions), by the same author: every session of every project in
  one list, to search and resume.
- Built into Claude Code: `/usage` shows the session's cost and, on a subscription, your usage by skill, subagent,
  plugin and MCP server over the last 24 hours or 7 days, with a Stats tab of activity and streaks; `/insights` has
  the model write a report about how you work, which spends tokens.
