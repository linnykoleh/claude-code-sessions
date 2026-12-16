# ccs — Claude Code Sessions

**Find and resume any [Claude Code](https://docs.anthropic.com/en/docs/claude-code) session, from any project.**
`claude --resume` shows only the sessions of the current folder; `ccs` shows every session you have run, in all your
projects, in one list. Search what you asked and what Claude answered, see what each session cost and which one needs
you, and press Enter to jump back into a session in its own folder. `ccs stat` opens a board of your usage in the
browser: cost, agent time and tokens by project and day, your past year of activity, and what your habits cost you
([Usage statistics](#usage-statistics-ccs-stat)).

[![Version](https://img.shields.io/github/v/tag/linnykoleh/claude-code-sessions?label=version&color=blue)](https://github.com/linnykoleh/claude-code-sessions/tags)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![macOS | Linux](https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey)

![ccs: sessions of all projects with cost, time and context fill, the selected session's lines added and removed, context and cache bars and prompts on the right; then search, renaming and sorting by a column](demo/ccs.gif)

*Made-up sessions. Type to search, press Enter to resume, click a column title to sort.*

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash
ccs        # the list of your sessions
ccs stat   # the board of your usage
```

It needs no administrator rights: the script installs uv and fzf only when they are missing or fzf is too old, then
`ccs` itself. [Install](#install) says what it does, or [read the script](install.sh) first.

## Why this one

- **All your sessions in one list.** Every project's sessions, newest first, and Enter resumes a session in its own
  folder, wherever you are.
- **Which session needs you.** `◐` Claude is working, `◉` it needs you (a question or a permission prompt), `○` it
  is waiting for your next prompt, `!` it stopped mid-turn. While the list is open, it refreshes itself
  ([Live list](#live-list)).
- **Find a session by what was said.** One search covers titles, projects, branches, dates, your prompts and Claude's
  replies; the preview shows the matching messages with the words highlighted ([Search](#search)).
- **What each session cost.** Every session shows its cost at API list prices, its time and how full its context is.
  On a subscription the cost is not what you pay: it shows how much work went into the session. The totals by day and
  project are on the board of [`ccs stat`](#usage-statistics-ccs-stat). The list's costs match
  [ccusage](https://github.com/ryoppippi/ccusage).
- **Where a session stopped.** The preview shows your prompts with Claude's last reply to each, newest first, the
  lines added and removed, and how much input came from the prompt cache.
- **Safe to reopen.** A session open in another terminal is not resumed twice without asking: `ccs` says where it runs
  and offers a copy. Ctrl-R renames a session, and Claude Code's own `/resume` shows the new name.
- **One command to install.** The computer needs only `curl` and Claude Code: the script installs uv and fzf, and uv
  fetches Python for `ccs` alone.
- **Stays on your machine.** `ccs` reads the files Claude Code keeps in `~/.claude` and writes there only when you
  rename a session. On its own it goes online once a week, for the public price table; nothing about your sessions
  leaves your machine.

Every key: [Usage](#usage). Every column: [Columns](#columns).

## Usage statistics: `ccs stat`

![ccs stat: the board in a browser on made-up data: the Overview, Projects, Usage and Insights pages in the dark theme, then Overview and Usage in the light one](demo/stat/board.gif)

*Made-up data. `ccs stat` opens the board; the switch at the top right picks Auto, Light or Dark.*

`ccs stat` reads the same transcripts as `ccs` and shows, on a board in your browser, how you use Claude Code over
time. The board has four pages:

- **Overview**: sessions, agent time, cost and tokens, with the change against the previous period of the same
  length (not for All), and bars of cost, agent time or tokens by day (by hour for Today, by week for periods over 92
  days), stacked by project, with the average.
- **Projects**: your projects ranked by cost, agent time or tokens; a click opens one, with its sessions, lines
  changed, pull requests and models.
- **Usage**: the last 14 days, your past year as a grid of dots with your streaks, the hours and weekdays you prompt,
  your models and tokens.
- **Insights**: what goes well and where usage leaks, such as cache rebuilds, long context, max effort, agents on top
  models or edits without a test, each with a tip and a link to Claude Code's docs.

```bash
ccs stat               # the board in your browser
ccs stat --anonymize   # project-a, project-b… in place of the names, for a screenshot
```

`ccs stat` keeps an archive that outlives Claude Code's cleanup of old sessions: numbers and names (session titles,
project folders, changed files, tools), never the text of your prompts or Claude's replies
([Privacy](docs/stat.md#privacy)). The page loads nothing from the network, so opening it sends nothing. The board
lists no single sessions; `ccs` does. [docs/stat.md](docs/stat.md) explains how each number is computed, the
thresholds of the insights, newer prices and how to keep more history.

## Install

One command, on macOS or Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash
```

The computer needs only `curl` and Claude Code: no Python, git, Homebrew or administrator rights. The script
installs what is missing and then the `ccs` command itself:

| What | Why | How |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | installs and runs `ccs` in its own environment | `mise use -g uv` when mise is active in your shell, else Homebrew, else uv's own installer into `~/.local/bin` |
| [fzf](https://github.com/junegunn/fzf) | the interactive list; 0.74.5 or later keeps it [live](#live-list) and sorts it by a click | `mise use -g fzf` when mise is active in your shell, else Homebrew, else its GitHub release into `~/.local/bin` |
| Python | runs `ccs` (3.11 or later) | downloaded by uv for `ccs` alone; a Python already on the computer is not used |
| `ccs` | this tool, with [rich](https://github.com/Textualize/rich) for the price table of `ccs stat prices` | `uv tool install` |

For an fzf older than 0.74.5, a newer one is installed the same way; one in `~/.local/bin` is replaced in place. If
that fails, the script warns, and `ccs` works with the old fzf, without the live list and sorting by a click.

When `~/.local/bin` (or `$XDG_BIN_HOME`) is not on your PATH yet, the script adds it to PATH in your shell's profile
(`uv tool update-shell`) and asks you to open a new terminal.

On Ubuntu and Debian `curl` may be missing: `sudo apt install curl`.

Already have uv and fzf? Install directly:

```bash
uv tool install https://github.com/linnykoleh/claude-code-sessions/archive/refs/heads/main.tar.gz
# or, with git:
pipx install git+https://github.com/linnykoleh/claude-code-sessions
```

From a clone:

```bash
git clone https://github.com/linnykoleh/claude-code-sessions.git
cd claude-code-sessions
./install.sh          # or: mise run install
```

## Upgrade

Run the install command again, the same way you installed:

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash
# or: uv tool upgrade --reinstall claude-code-sessions-cli
# or: pipx reinstall claude-code-sessions-cli
# or, in a clone: git pull && ./install.sh
# or: ccs stat update   (reinstalls ccs from GitHub with uv; fzf stays as it is)
```

The script prints the version change, for example `Upgraded ccs 0.8.0 -> 0.8.1`. `ccs --version` shows the version
you have.

## Usage

```bash
ccs                 # interactive list
ccs -s kafka lag    # only sessions that have both words, as if typed in the list
ccs --list          # plain table, no fzf
ccs --version
ccs --help
```

| Key | Action |
|---|---|
| type | search titles, projects, branches, dates and conversations ([Search](#search)) |
| ↑ ↓ | move; the preview follows |
| click a column title | sort the list by it; click it again for the other way ([Sorting](#sorting)) |
| Enter | resume the session in its folder (`cd <folder> && claude --resume <id>`) |
| Ctrl-R | rename the session; Claude Code's own `/resume` shows the new name too |
| Esc | quit |

A session that is already running is not opened a second time without asking:

- A background session (`claude --bg`) is attached: `claude attach` with the id of its background job.
- A session open in another terminal or an IDE (`◐`, `◉` or `○`): `ccs` says where it is open (pid and terminal) and
  asks whether to open a copy (`claude --resume <id> --fork-session`) or to resume it anyway. Enter cancels.

Ctrl-R writes the name the way `/rename` does and keeps the session's place in Claude Code's own list. A session
that is open in a running Claude is not renamed, because that Claude would write its old name back: use `/rename`
there.

### Search

What you type is looked up everywhere at once: in the title, the project, the git branch, the day of the last message,
your prompts and Claude's replies. Tool calls, their output and subagents are left out, so a match in a conversation
is something that was said.

| Type | Finds |
|---|---|
| `payments` | sessions in the `payments-api` project |
| `06.12` | sessions last active on 6 December, the day as the list shows it |
| `2026-11-2` | sessions last active 20–29 November 2026: you can type a day as `2026-11-24` too |
| `PAY-512` | sessions on the branch `PAY-512-refund-retries` |
| `payments retry` | sessions of `payments-api` that mention a retry |
| `"retry policy"` | sessions where the phrase was said |

- Every word has to occur somewhere in the session, but the words may come from different places; case does not
  matter. A word matches inside longer words, so a stem finds its forms: `кеш` finds `кешу` and `кешування`.
- `"retry policy"` in quotes is one phrase.
- The preview shows the messages that match, newest first, with the words highlighted, under a line that says how
  many there are (`Found      7 messages, newest first`); when only the title, project, branch or date matches, it
  shows the conversation. The words are highlighted in the title at the top of the preview too.

`ccs -s WORDS` opens the list with the words typed in, and `ccs -s WORDS --list` prints the matching sessions.

The first run of `ccs` also reads the text of all sessions for the search; after that only changed sessions are read
again.

`--list` is handy in scripts. It prints a header row, then a row per session, with the columns separated by tabs:
status, LAST ACTIVITY, PROJECT, COST, TIME and CTX, then TITLE, which the open list leaves to the preview. LAST
ACTIVITY reads `2026-12-06 17:40`, which sorts and compares as text:

```bash
ccs --list | grep payments-api                            # all sessions of one project
ccs -s "retry policy" --list                              # sessions that mention the phrase
ccs --list | awk -F'\t' 'NR > 1 && $2 >= "2026-11-20"'    # sessions since 20 November
```

### Sorting

Click LAST ACTIVITY, PROJECT, COST, TIME or CTX at the top of the list to sort by that column, and click it again
to sort the other way. Each column you can sort by has a triangle after its title. A solid one (▲ or ▼) marks the
column the list is sorted by and its direction; a hollow one (△ or ▽) shows which way a first click sorts.

| Column | First click | Second click |
|---|---|---|
| LAST ACTIVITY | newest first, as the list opens | oldest first |
| PROJECT | A to Z | Z to A |
| COST, TIME, CTX | largest first | smallest first |

A click on the column the list is already sorted by turns the order around: right after the list opens, a click on
LAST ACTIVITY shows the oldest first.

- PROJECT keeps the sessions of each project together, newest first, so everything you did in a project is in one
  place. Upper and lower case sort together.
- Equal values go newest first. Sessions without a price (`—`) or without a context go last either way.
- After a sort the list starts from the top, with the cursor on the first row; what you type is searched within
  the order you chose.
- A session started while the list is open shows up at the top, whatever the sort; the next click on a column title
  puts it in its place.
- `ccs` always opens sorted newest first. Sorting needs fzf 0.74.5 or later, as the [live list](#live-list) does.

### Columns

The line above the column titles counts the listed sessions by status: working, needs you, waiting and stopped
mid-turn. The counter under the search line says how many sessions are listed in all.

| Column | Meaning |
|---|---|
| (status) | what the session is doing now; the marks are below the table |
| LAST ACTIVITY | when the last message was, in local time: the time, then the day (`17:40 06.12.2026`). The preview dates the messages the same way |
| PROJECT | the folder the session ran in; a rare long name is cut with `…` |
| COST | what the tokens would cost at Anthropic API list prices, subagents included. On a subscription this is not what you pay; it shows how much work went into the session |
| TIME | from the first to the last message, breaks included (the agent time of `ccs stat` counts a pause as five minutes at most) |
| CTX | how full the context window was at the last answer: green below 50 %, yellow up to 80 %, red from 80 %, when Claude Code is about to compact |

- `◐` (green, turning) **working**: Claude is working in the session right now.
- `◉` (pink) **needs you**: a permission prompt, a question or a dialog waits for your answer.
- `○` (blue) **waiting**: the session is open and waits for your next prompt.
- `!` (red) **stopped mid-turn**: the session is closed, and Claude did not finish its last turn, because you pressed
  Esc, declined a tool, or got no answer to your last prompt.
- Blank: the session is closed, and Claude finished its turn.

PROJECT is as wide as the project names of nearly all your sessions, up to 28 characters, so one long name does not
push COST away from all the others. In a narrow terminal the extra cell before CTX is dropped first, then PROJECT
shrinks, down to 12 characters, so that the row still fits.

CTX takes the model's context window from LiteLLM's table (1M for current models). A model missing from the table
counts as 200K, and a session that already held more than its model's window counts as 1M.

The list has no title column. The title is the first line of the preview, `Title`, shown in full on as many lines as
it needs. It is the name you gave the session with `/rename`; without one, Claude's title; without that, your first
prompt, cut at 200 characters.

Under the title, the preview shows:

- the session's folder, branch and session ID;
- **Changes**: the lines Claude added (green `+`) and removed (red `-`) with Edit and Write, subagents included,
  counted the way `git diff --stat` counts them. Changes made through Bash (`sed`, `git checkout`) and your own edits
  are not in the transcript, so they do not count;
- **Context**: how full the context window is, with the tokens and the model;
- **Cache**: how much of the session's input Claude read from the prompt cache, subagents included. Cached input
  costs a tenth of the input price or less, so green is good there.

Below them is the conversation, newest first, so you see where the session stopped. The line above it,
`Prompts    64, newest first`, counts the prompts.

- Each prompt comes with Claude's last reply to it, which mostly says what Claude did or found. A prompt is cut at
  300 characters; a reply at 200, without its Markdown.
- `── 2h break ──` marks a pause of 30 minutes or more.
- A long session shows its newest 40 exchanges, then how many are left out, and last the very first exchange: what
  the session set out to do.
- Text that Claude Code itself puts in the transcript, such as a skill's instructions or the summary `/compact`
  leaves, is not shown as your prompt.

### Live list

With fzf 0.74.5 or later, the list refreshes itself about three times a second while it is open: the status marks
and the counts above the column titles follow what each Claude Code is doing, and `◐` turns while Claude works.

The rows do not move, so the cursor stays on its session. A session started after the list opened, or one that now
matches your search, shows up when you next press a key.

A transcript that keeps growing is read again at most every two seconds, so the cost, time and context of a working
session, and the Changes and Cache lines of its preview, follow a little behind. Each refresh runs `ccs` once, about
45 ms of CPU, so an open list takes about an eighth of one core. With an older fzf, the statuses are those of the
moment the list opened, and they change only when you type.

## How it works

- Claude Code stores each session's transcript as `~/.claude/projects/<project>/<session-id>.jsonl`, and its
  subagents under `<session-id>/subagents/`. A running Claude Code registers its session in
  `~/.claude/sessions/<pid>.json` with its status (busy, waiting or idle), which gives `◐`, `◉` and `○`. `ccs`
  reads these files, and writes to `~/.claude` only when Ctrl-R renames a session the way `/rename` does. Your
  sessions never leave your machine.
- Prices come from
  [LiteLLM's public price table](https://github.com/BerriAI/litellm/blob/main/model_prices_and_context_window.json),
  the same source [ccusage](https://github.com/ryoppippi/ccusage) uses. `ccs` downloads it once a week and keeps
  only the Claude models. The list's costs match ccusage within a few cents per session, except for sessions forked
  from another session. `ccs stat` has a price table of its own that also prices fast mode and long prompts, so its
  totals can differ ([How the numbers are computed](docs/stat.md#how-the-numbers-are-computed)).
- Everything it reads is cached in `~/.cache/cc-sessions`: `index-v<N>.json` for the list, `text-v<N>.json` for
  search and `prices-v<N>.json` for prices. The first run reads all sessions, about 10 seconds for 3 GB, and counts
  them as it goes (`reading sessions, preparing cache 142/389`); after that only sessions that changed are read again.

Settings, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` | where Claude Code keeps its data |
| `XDG_CACHE_HOME` | `~/.cache` | where the cache goes |
| `CCS_OFFLINE` | unset | any non-empty value: never download prices; COST shows `—` unless a price table was cached earlier |
| `FZF` | `fzf` on PATH | path to a specific fzf binary |

`ccs stat` and the install script read a few more, such as `CCS_REPO`, `CCSTAT_DATA_DIR` and `CCSTAT_OFFLINE`:
[Environment variables](docs/stat.md#environment-variables).

## Keep more history

Claude Code deletes sessions older than 30 days by default. To keep a year of them, add this to
`~/.claude/settings.json`:

```json
{ "cleanupPeriodDays": 365 }
```

`ccs stat` keeps a session's numbers in its archive after Claude Code deletes the transcript. A hook in
[docs/stat.md](docs/stat.md#keep-more-history) keeps the archive up to date.

## Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash -s -- --uninstall
# or: uv tool uninstall claude-code-sessions-cli && rm -rf ~/.cache/cc-sessions ~/.cache/ccstat
```

uv and fzf stay installed, and so does the `ccs stat` archive in `~/.local/share/ccstat`, so installing again starts
with your history. To delete the archive too, add `--purge` (`bash -s -- --uninstall --purge`). If you added the
`ccs stat` hook, remove it from `~/.claude/settings.json` yourself.

## Troubleshooting

- **`ccs: command not found` after installing.** Open a new terminal: the script added `~/.local/bin` to PATH in
  your shell's profile, and a terminal opened before that does not see it. If it is still not found, run
  `uv tool update-shell` and open a new terminal.
- **COST shows `—`.** The price table could not be downloaded (no internet, proxy) and none is cached yet, or the
  model is too new for the table. It fills in on a later run.
- **Old sessions are missing.** Claude Code already deleted them; see [Keep more history](#keep-more-history).
- **`ccs stat` says something is wrong.** See [Troubleshooting in docs/stat.md](docs/stat.md#troubleshooting).
- **"Folder … no longer exists".** The project folder was moved or deleted. The message shows the session ID, so you
  can still run `claude --resume <id>` from the new location.

## See also

[claude-code-statusline](https://github.com/linnykoleh/claude-code-statusline): a status line for Claude Code that
shows what every prompt costs, and why: context and the usage limits, the tools and subagents at work, and the tokens
and dollars of this session, this project and all your projects.

## Development

```bash
mise install                     # uv and fzf
mise run test                    # or: uv run --group dev pytest -q
mise run lint                    # or: uv run --group dev ruff check . (the code of ccs stat)
uv run ccs --list                # run from the checkout
uv run ccs stat                  # the board, from the checkout
python demo/record.py            # re-record demo/ccs.svg on made-up sessions (needs tmux and fzf)
python demo/gif.py               # then demo/ccs.gif from its frames (needs Chrome and ffmpeg)
uv run python demo/stat/gif.py   # demo/stat/board.gif: the board's pages on made-up data (Chrome, ffmpeg)
uv run python demo/social.py     # demo/social-preview.png, the picture a link to the repository shows (Chrome)
```

The code is in `src/ccs/`: `sessions.py` reads transcripts, `pricing.py` handles prices, `index.py` the cache,
`prepare.py` fills it on the first run, `progress.py` draws the progress line, `cli.py` the list and fzf, `search.py`
search, `launch.py` how a session is opened, and `stat/` is `ccs stat` ([its notes](docs/stat.md#development)). The
command is `main` in `__init__.py`: it hands `ccs stat …` to `stat/cli.py` before the list's modules are loaded, and
everything else to `cli.py`. `__main__.py` is `python -m ccs`, which fzf runs for every refresh, preview and click.
