# ccs stat — Claude Code statistics

`ccs stat` shows how you use [Claude Code](https://docs.anthropic.com/en/docs/claude-code) on a board in your browser:
an overview of your sessions, agent time, tokens and cost, your projects ranked and in detail, your usage by day, hour,
weekday and model with your past year of activity, and insights into your habits: what goes well and where usage
leaks. It reads Claude Code's own files on your computer and keeps an archive of the numbers and names (never the
text of your prompts or Claude's replies) that outlives Claude Code's cleanup of old sessions. It comes with
[ccs](../README.md): install ccs and run `ccs stat`.

![ccs stat: the board in a browser on made-up data: the Overview, Projects, Usage and Insights pages in the dark theme, then Overview and Usage in the light one](../demo/stat/board.gif)

## Install and upgrade

`ccs stat` comes with ccs: [its install command](../README.md#install) installs both, and the statistics need nothing
more than the session list does. `ccs stat update` installs the latest ccs over yours with uv and says what changed, as
the install command does (`Upgraded ccs 0.8.0 -> 0.8.1`); [Upgrade](../README.md#upgrade) lists the other ways.
`ccs stat --version` shows the version you have.

## Usage

```bash
ccs stat                      # the board in your browser
ccs stat --no-open            # only write it (the path is printed)
ccs stat --project api        # only the projects whose path contains "api"
ccs stat --anonymize          # project-a, project-b… in place of the names, for a screenshot
```

`ccs stat` writes a page to ccs stat's cache folder and opens it in your default browser; `--no-open` only writes it.
It looks like Apple's own apps: light or dark as your system is, or as the switch at the top right picks (Auto, Light,
Dark; the browser remembers it). On the left are the projects, by name alone (one without a session in the period is
dimmed), and All Projects with how many there are; a click picks one or more of them, and All Projects all again. On
top are the pages and the period: today, 7, 30 or 90 days or all (all when it opens); a session counts in every period
it was active in. The board lists no sessions: `ccs` does.

- **Overview**: tiles of the sessions, agent time, cost and tokens, with the change against the previous period of
  equal length; cost (or agent time, or tokens) as bars stacked by project, a bar a day (an hour today, a week past 92
  days), each project in a colour of its own, with the daily average dashed; and the three insights that matter most.
- **Projects**: the projects ranked by the metric, with their share of it, sessions, agent time, cost, tokens and the
  day each was last active. A click opens one: its figures, average session, cost per session, lines changed, pull
  requests, its bars, its share of everything, its models and its insights.
- **Usage**: the last 14 days whatever the period, each with its bar by project, sessions, agent time, cost and tokens,
  and this week against the week before; the past year of agent time as a grid of dots, a column a week, with the
  active days, streaks and the busiest day; prompts by hour of day and by weekday; cost by model family; tokens by
  kind with the cache hit rate; and records.
- **Insights**: the habits ccs stat checks, judged on the period and the projects picked, as going well, worth a look
  or needing a fix, each with its figure, what good looks like, a tip and a link to Claude Code's docs. They need ten
  sessions or more; a check without enough data says why. A check judges the figure as it shows it, and the habits
  of a session (its cache, context, effort, agents, edits, prompts for permission, interruptions) count whole in
  every period it was active in, while prompts, lines, tokens and models count on their own days.

![The Usage page in the light theme: the last 14 days with a bar by project and their sessions, agent time, cost and tokens; the past year as a grid of dots](../demo/stat/board-usage.png)

![The Insights page in the light theme: a ring of the checks that look good, then the ones worth a look, each with its figure, what good looks like, a tip and a link to the docs](../demo/stat/board-insights.png)

The insights and their thresholds (Claude Code's docs, and guesses where the docs say nothing):

| Check | Good | Needs a fix |
|---|---|---|
| Cache hit rate: cache reads of all input, of the main thread and of the agents apart (30 replies or more each); the worse counts | 90 % or more | under 80 % |
| Cache rebuilt after breaks: what writing the cache again after a pause longer than its lifetime cost, of the main thread's cost | under 3 % | 10 % or more |
| Turns over 400K tokens: the main thread's cost on turns with more context | under 10 % | over 25 % |
| Max effort: cost of the replies at max effort | under 10 % | over 50 % |
| Agents on top models: the agents' cost on Opus, Fable or Mythos, once agents spend 30 % of the cost | under 50 % | over 90 % |
| Checks after edits: sessions that edit code and run a test, lint or build after the last edit | 70 % or more | under 40 % |
| Failed edits, of the edits that ran (30 or more) | under 2 % | over 5 % |
| Permission prompts: calls you allowed or refused by hand, or auto mode blocked, per 100 calls (30 or more) | under 1 | over 5 |
| Interrupted sessions: sessions you interrupted 3 times or more | none | — |
| Limit hits: requests refused at a plan limit | none | 5 a week or more |
| Hook failures | none | 5 a session or more |
| Spend per active day: the period's cost over its days with a prompt | $30 or less | — |

Agent time is each session's active time: the gaps between its prompts, responses and tool calls, each cut to five
minutes. Sessions that run at once each count theirs, so the sessions add up to the total. The page loads nothing: its data is in it, and its
Content-Security-Policy runs only its own script.

| Command | Does |
|---|---|
| `ccs stat` | writes the board and opens it in your browser; `--no-open` only writes it |
| `ccs stat prices` | the price table behind every dollar figure; `ccs stat prices update` fetches newer prices ([Newer prices](#newer-prices)) |
| `ccs stat sync` | brings the archive up to date and prints nothing, for a hook ([Keep more history](#keep-more-history)) |
| `ccs stat update` | installs the latest ccs, with its statistics ([Install and upgrade](#install-and-upgrade)) |

Every command takes `--project NAME` (only the projects named NAME or whose path contains it), `--model MODEL` (only a
model id or a family: `opus`, `sonnet`…), `--tz ZONE` (count days in this time zone, such as `Europe/Kyiv`),
`--anonymize` and `--refresh` (read every transcript again). The first run reads all your transcripts, a few seconds
for a few GB; after that, only the files that changed.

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
  few percent below `/usage`.
- **Days** are your local days (or those of `--tz`), daylight saving time included; a session over midnight counts in
  both days. Agent time adds up the time between a session's prompts, responses and tool results, counting a pause
  as 5 minutes at most; sessions that run at the same time each count theirs.
- **Only the transcripts count.** Claude Code deletes transcripts older than `cleanupPeriodDays` (30 days by default),
  and the board begins on the day of the oldest transcript the archive has read ([Keep more history](#keep-more-history)).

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

From then on, the board prices with the shipped table and that file on top. A model the table lacks is added; for
a model it has, the file's rates count only when the file is newer than the table. Fast-mode rates, the US multiplier
and web searches stay as the table has them. When the file adds or changes a price, `ccs stat prices` dates the table
by the later of the two days and `ccs stat prices --json` lists the file among the sources. A file that cannot be read
or fails the checks is ignored with a line of warning, and deleting it undoes the update.

## Privacy

- `ccs stat` reads Claude Code's folder (`~/.claude` or `$CLAUDE_CONFIG_DIR`) and never writes to it. It does not open
  `*.key` files, `shell-snapshots/` or `paste-cache/`, and skips the transcript lines that hold your last prompt or
  account ids without decoding them.
- Its archive holds numbers, times, ids, the names of models, tools, MCP servers, skills and slash commands, project
  folders, the paths of changed files, session titles and the `repo#number` of pull requests. It never keeps the text
  of your prompts, Claude's replies, commands or files. Only you can read it: `ccs stat` makes its data folder
  (`~/.local/share/ccstat` or `$CCSTAT_DATA_DIR`) with mode 700, and the archive, its lock and the board's page with
  mode 600, whatever your umask.
- The board loads nothing, so opening it sends nothing, but it holds your project names unless you make it with
  `--anonymize`. It holds no session's title.
- `ccs stat` sends nothing from your computer unless you run one of two commands, and there is no telemetry:
  - `ccs stat update` downloads the new version of ccs with uv;
  - `ccs stat prices update` downloads one public file, LiteLLM's price list, and sends nothing about you or your
    computer but a generic User-Agent, `ccs/<version>` ([Newer prices](#newer-prices)).

## Environment variables

All optional:

| Variable | Default | Meaning |
|---|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` | where Claude Code keeps its data; each folder gets its own archive |
| `CCSTAT_DATA_DIR` | `$XDG_DATA_HOME/ccstat`, else `~/.local/share/ccstat` | the archive (`archive-<id>.db`) |
| `XDG_CACHE_HOME` | `~/.cache` | ccs stat's cache folder is `$XDG_CACHE_HOME/ccstat`: the board's page and the price cache (`prices-litellm.json`) |
| `CCS_REPO` | the `main` tarball on GitHub | where `install.sh` and `ccs stat update` install ccs from: a URL, a tarball or a clone |
| `CCSTAT_OFFLINE` | unset | any value but empty, `0`, `false`, `no` or `off` stops `ccs stat prices update` before it connects |
| `TZ` | the system's time zone | the zone days are counted in, unless `--tz` is given |
| `NO_COLOR`, `FORCE_COLOR` | unset | whether `ccs stat prices` prints its table in colour |
| `CCSTAT_NOW` | the current time | an ISO 8601 time to make the board at, for demos |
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

[Uninstalling ccs](../README.md#uninstall) removes `ccs stat` with it, and its cache folder with the price cache and
the board's page. It keeps the archive of your statistics in `~/.local/share/ccstat`, so installing again starts with
your history; `--uninstall --purge` deletes the archive too. If you added the hook, remove it from
`~/.claude/settings.json` yourself.

## Troubleshooting

- **The board is empty.** `ccs stat` reads `~/.claude/projects`. If Claude Code keeps its data elsewhere, point
  `CLAUDE_CONFIG_DIR` at that folder.
- **The board begins later than you used Claude Code.** Claude Code already deleted the older transcripts; see
  [Keep more history](#keep-more-history).
- **"found no browser to open the page in".** The page is written anyway: open the file the line before names.
- **"ignoring the price cache".** The file that `ccs stat prices update` saved cannot be read or fails the checks, so
  the prices shipped with `ccs stat` are used. Run `ccs stat prices update` again, or delete the file the line names.
- **"another ccs stat is updating the archive; reading it as it is".** A sync, perhaps the hook's, is running; the
  board shows the archive as it was, and the next run catches up.
- **A warning that the archive was set aside.** The archive was damaged. `ccs stat` kept it as
  `archive-<id>.db.corrupt-<time>` beside a new one, and fills the new one from the transcripts still on disk.
- **`ccs stat update` says uv is not on PATH, or that uv does not run.** Run the install command; it installs uv too.

## Development

[Development](../README.md#development) in the README has the commands for the tests and the lint. Beside them, for
the statistics:

```bash
uv run ccs stat                                            # run from the checkout
uv run python demo/stat/make_demo.py /tmp/ccstat-demo      # made-up data, then:
CLAUDE_CONFIG_DIR=/tmp/ccstat-demo CCSTAT_DATA_DIR=/tmp/ccstat-demo-data uv run ccs stat
uv run python demo/stat/gif.py                             # demo/stat/board.gif, the README's (Chrome, ffmpeg)
python3 scripts/privacy_check.py         # before a push: nothing private in the files git tracks
uv run python scripts/check_prices.py    # prices.json against Anthropic's pricing page
```

The code is in `src/ccs/stat/`: `ingest/` reads the transcripts and Claude Code's other files into the archive,
`pricing/` holds the price table, `metrics/` computes the board's numbers, `render/` holds the board's page
(`board.html`, its style and script) and the console of `ccs stat prices`, `board.py` writes and opens the board, and
`commands/` has one module per subcommand.
Its tests are in `tests/stat/`; they build their Claude Code folders from `tests/stat/builders.py` and never read
yours. ruff checks this code alone.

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
  the model write a report about how you work, which spends tokens.
