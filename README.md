# ccs — Claude Code Sessions

**Every [Claude Code](https://docs.anthropic.com/en/docs/claude-code) session you have run, in all your projects, in
one list.** Search what you asked and what Claude answered, see what each session cost and which one needs you, and
press Enter to jump back into a session in its own folder.

[![Version](https://img.shields.io/github/v/tag/linnykoleh/claude-code-sessions?label=version&color=blue)](https://github.com/linnykoleh/claude-code-sessions/tags)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![macOS | Linux](https://img.shields.io/badge/platform-macOS%20%7C%20Linux-lightgrey)
![Zero dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)

`ccs stat` shows how you use Claude Code over time, in one window with a tab for each screen: what it costs by project, model and day, how full the context gets, how close you run to your plan's limits, and which habits cost you the most ([Usage statistics](#usage-statistics-ccs-stat)).

![ccs: statistics on top, sessions of all projects below with cost, time and context fill, the selected session's lines added and removed, context and cache bars and prompts on the right; then search, renaming and sorting by a column](demo/ccs.svg)

*Made-up sessions. Type to search, press Enter to resume, click a column title to sort.*

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash
```

## Why this one

- **All your sessions in one list.** Claude Code's own `claude --resume` shows only the sessions of the current folder.
  `ccs` shows those of every project, newest first, and Enter resumes a session in its own folder, wherever you are.
- **Which session needs you.** `◐` Claude is working, `◉` it waits for your answer, `○` it waits for your next prompt,
  `!` it stopped before finishing its turn. The list refreshes itself while it is open: the [live list](#live-list).
- **Find a session by what was said.** One search covers titles, projects, branches, dates, your prompts and Claude's
  replies; the preview shows the matching messages with the words highlighted. [Search](#search).
- **What each session cost.** Cost at API list prices, time and context fill for every session; totals for today,
  the last 7 and 30 days and all the sessions kept, and the three most expensive projects. The numbers match
  [ccusage](https://github.com/ryoppippi/ccusage).
- **Where a session stopped.** The preview shows your prompts with Claude's last reply to each, newest first, the
  lines added and removed, and how much input came from the prompt cache.
- **Safe to reopen.** A session open in another terminal is not resumed twice without asking: `ccs` says where it runs
  and offers a copy. Ctrl-R renames a session, and Claude Code's own `/resume` shows the new name.
- **One command to install.** The computer needs only `curl`: the script brings uv, fzf and Python. Plain Python, no
  packages.
- **Stays on your machine.** `ccs` reads the files Claude Code keeps in `~/.claude`. The only network request
  downloads the public price table, once a week.

Every key: [Usage](#usage). Every column: [Columns](#columns).

## Install

One command, on macOS or Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash
```

The computer needs only `curl` and Claude Code: no Python, git, Homebrew or administrator rights. The script
installs what is missing and then the `ccs` command itself:

| What | Why | How |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | installs and runs `ccs` in its own environment | `mise use -g uv`, else Homebrew, else uv's own installer into `~/.local/bin` |
| [fzf](https://github.com/junegunn/fzf) | the interactive list; 0.74.5 or later keeps it [live](#live-list), so an older one is replaced | `mise use -g fzf`, else Homebrew, else its GitHub release into `~/.local/bin` |
| Python | runs `ccs` (3.11 or later) | downloaded by uv for `ccs` alone; a Python already on the computer is not used |
| `ccs` | this tool, with [rich](https://github.com/Textualize/rich) and [Textual](https://github.com/Textualize/textual) for the window of `ccs stat` | `uv tool install` |

When `~/.local/bin` is not on your PATH yet, the script adds it in your shell's profile (`uv tool update-shell`)
and asks you to open a new terminal.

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
# or: ccs stat update
# or: uv tool upgrade --reinstall claude-code-sessions-cli
# or: pipx reinstall claude-code-sessions-cli
# or, in a clone: git pull && ./install.sh
```

The script prints the version change, for example `Upgraded ccs 0.6.0 -> 0.7.0`. `ccs --version` shows the version you have.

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

- A background session (`claude --bg`) is attached with `claude attach <id>`.
- A session open in another terminal or an IDE (`◐`, `◉` or `○`): `ccs` says where it is open (pid and terminal) and asks
  whether to open a copy (`claude --resume <id> --fork-session`) or to resume it anyway. Enter cancels.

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
| `2026-11-2` | sessions last active 20–29 November 2026: the day is found as `2026-11-24` too |
| `PAY-512` | sessions on the branch `PAY-512-refund-retries` |
| `payments retry` | sessions of `payments-api` that mention a retry |
| `"retry policy"` | sessions where the phrase was said |

- Every word has to occur somewhere in the session, in any case; the words may come from different places. A word
  matches inside longer words, so a stem finds its forms: `кеш` finds `кешу` and `кешування`.
- `"retry policy"` in quotes is one phrase.
- The preview shows the messages that match, newest first, with the words highlighted, under a line that says how
  many there are (`Found      7 messages, newest first`); when only the title, project, branch or date matches, it
  shows the conversation. The words are highlighted in the title at the top of the preview too.

`ccs -s WORDS` opens the list with the words typed in, and `ccs -s WORDS --list` prints the matching sessions.

The first search reads the text of all sessions (a few seconds); after that only changed sessions are read again.

`--list` is handy in scripts. Its rows end with the TITLE column, which the open list leaves to the preview, and give the last activity as `2026-12-06 17:40`, which sorts and compares as text:

```bash
ccs --list | grep payments-api                    # all sessions of one project
ccs -s "retry policy" --list                      # sessions that mention the phrase
ccs --list | awk -F'\t' '$2 >= "2026-11-20"'         # sessions since 20 November
```

### Sorting

Click LAST ACTIVITY, PROJECT, COST, TIME or CTX at the top of the list to sort by that column, and click it again
to sort the other way. Every column you can sort by has a triangle after its title: the solid one (▲ or ▼)
marks the column that sorts the list and its direction, a hollow one (△ or ▽) shows which way a first click sorts.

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
- Every `ccs` opens newest first. Sorting needs fzf 0.74.5 or later, as the [live list](#live-list) does.

### Statistics

The table on top sums your sessions for today, the last 7 days, the last 30 days and everything `ccs` can see. The last row, All, is dated by your oldest session: Claude Code deletes sessions older than `cleanupPeriodDays` in `~/.claude/settings.json` (30 days by default), so raise it to keep a longer history. A session counts in a period if you worked in it then. COST and CLAUDE TIME count only what was spent in the period, by the day of each message, so a session started yesterday and continued today adds only today's part to Today. CLAUDE TIME is how long Claude worked on its turns, not how long the session was open. Top names the three projects that cost the most overall.

The line above the column titles counts the listed sessions that are working, need you, wait for a prompt or stopped mid-turn; the counter under the prompt says how many are listed in all.

### Columns

| Column | Meaning |
|---|---|
| (status) | `◐` (green, turning) Claude is working in it right now; `◉` (pink) it needs you: a permission prompt, a question or a dialog waits for your answer; `○` (blue) it is open and waits for your next prompt; `!` (red) it was closed before Claude finished its turn: you pressed Esc, declined a tool, or your last prompt got no answer. Blank: closed after Claude answered |
| LAST ACTIVITY | when the last message was, in local time: the time, then the day (`17:40 06.12.2026`). The preview dates the messages the same way |
| PROJECT | the folder the session ran in. The column is as wide as the names of nearly all your sessions (up to 28 characters), so a project with a rare long name is cut with `…` instead of pushing COST away from all the others. CTX stands a cell further from TIME; a narrow terminal takes that cell away first, then cuts PROJECT further, down to 12 characters, so that the row still fits |
| COST | what the tokens would cost at Anthropic API list prices, subagents included. On a subscription this is not what you pay; it shows how much work went into the session |
| TIME | from the first to the last message |
| CTX | how full the context window was at the last answer: green below 50 %, yellow up to 80 %, red from 80 %, when Claude Code is about to compact. The window comes from LiteLLM's table (1M for current models); a session that already held more than 200K counts as 1M |

The list has no title column: the title is the preview's first line, `Title`, in full, a long one on as many lines as it needs. It is the name you gave the session with `/rename`, else Claude's title, else your first prompt; only a first prompt can be long enough to be cut there, at 200 characters.

Under the title, the preview names the session's folder, branch and session ID, then Changes: how many lines Claude added (green `+`) and removed (red `-`) in the session with Edit and Write, subagents included, counted the way `git diff --stat` counts them. Changes made through Bash (`sed`, `git checkout`) and your own edits are not in the transcript, so they do not count. Two bars follow: Context, how full the context window is (tokens and model), and Cache, how much of the input Claude read from the prompt cache over the whole session, subagents included. Cached input costs a tenth, so green is good there.

Below them is the conversation, newest first, so you see where the session stopped; the line above it, `Prompts    64, newest first`, says how many prompts the session has. Each of your prompts comes with Claude's last reply to it, which mostly says what Claude did or found; a reply is cut at 200 characters and loses its Markdown, a prompt at 300. A line like `── 2h break ──` marks where you were away for 30 minutes or more. A long session shows its newest 40 exchanges, then how many are left out, and last the very first one: what the session set out to do. Text that Claude Code puts in the transcript itself, such as a skill's instructions or the summary `/compact` leaves, is not shown as your prompt.

### Live list

With fzf 0.74.5 or later, the list refreshes itself about three times a second while it is open: the status marks and the count above the column titles follow what each Claude Code is doing, and `◐` turns while Claude works. The rows stay where they are, so the cursor stays on its session: a session started since the list opened, or one that has come to match your search, shows up with the next key you press. A transcript that keeps growing is read again at most every two seconds, so the cost, time and context of a working session, and the Changes and Cache lines of its preview, follow a little behind. Each refresh runs `ccs` once, about 45 ms of CPU, so an open list takes roughly a tenth of one core. With an older fzf, the statuses are those of the moment the list opened, and they change only when you type.

## Usage statistics: `ccs stat`

`ccs stat` reads the same transcripts and shows how you use Claude Code over time: what it costs by project, model and day, how full the context gets, how many lines Claude changed, how close you run to your plan's limits, and which habits cost you the most. It keeps an archive of the numbers (never the text) that outlives Claude Code's cleanup of old sessions, and judges your habits by rules, without spending a token.

![ccs stat in a terminal: one window with a tab for each screen. The Overview tab with the cost, sessions, tokens, code, context and active days of the last 30 days, the cost per day, a year of activity, the top projects, models, limits and the verdict of the habit checks; then the Habits tab with strengths and opportunities, the Projects tab and a project opened from it, and the Models, Time and Code tabs](demo/stat/ccs-stat.svg)

```bash
ccs stat               # everything in one window, a tab for each screen
ccs stat --period 7d   # the same for the last 7 days (also 90d, ytd, all, or --since and --until)
ccs stat html          # everything on one HTML page with charts, opened in your browser
```

| Key | Action |
|---|---|
| ← → or 1–9 | the tabs: Overview, Habits, Projects, Models, Time, Code, Tools, Context, Limits |
| ↑ ↓ | move over the projects; the other tabs scroll |
| Enter | open the project under the cursor; Esc goes back |
| Esc | quit |

Sessions have no tab: `ccs` shows each session. In a pipe and inside Claude Code (`/ccstat`), `ccs stat` prints the overview, and `ccs stat --json` gives its numbers to a script. What each tab shows, the screens one by one, the HTML page, `/ccstat` and how each number is computed: [docs/stat.md](docs/stat.md).

## How it works

- Claude Code stores each session as `~/.claude/projects/<project>/<session-id>.jsonl`, and its subagents under `<session-id>/subagents/`. A running Claude Code registers its session in `~/.claude/sessions/<pid>.json` with its status (working, waiting for you, idle), which gives `◐`, `◉` and `○`. `ccs` reads these files and nothing else; your sessions never leave your machine.
- Prices come from [LiteLLM's public price table](https://github.com/BerriAI/litellm/blob/main/model_prices_and_context_window.json), the same source [ccusage](https://github.com/ryoppippi/ccusage) uses. `ccs` downloads it once a week and keeps only the Claude models. Costs match ccusage within a few cents per session, except for sessions forked from another session.
- Everything it reads is cached in `~/.cache/cc-sessions`: `index-v<N>.json` for the list, `text-v<N>.json` for search. The first run reads all sessions (a few seconds for a few GB); after that only sessions that changed are read again.

Settings, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` | where Claude Code keeps its data |
| `XDG_CACHE_HOME` | `~/.cache` | where the cache goes |
| `CCS_OFFLINE` | unset | `1` = never download prices; COST shows `—` until a price table is cached |
| `FZF` | `fzf` on PATH | path to a specific fzf binary |

## Keep more history

Claude Code deletes sessions older than 30 days by default. To keep a year of them, add this to `~/.claude/settings.json`:

```json
{ "cleanupPeriodDays": 365 }
```

`ccs stat` keeps the numbers of a session in its archive after Claude Code deletes the transcript: [Keep more history](docs/stat.md#keep-more-history) has a hook that keeps the archive up to date.

## Uninstall

```bash
curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash -s -- --uninstall
# or: uv tool uninstall claude-code-sessions-cli && rm -rf ~/.cache/cc-sessions ~/.cache/ccstat
```

uv and fzf stay installed, and so does the archive of your statistics in `~/.local/share/ccstat`, so installing again starts with your history. To delete it and the limit snapshots too, add `--purge` (`bash -s -- --uninstall --purge`). If you added `/ccstat` to Claude Code, run `ccs stat claude-command uninstall` first, and remove the status line script or the hook of `ccs stat` from `~/.claude/settings.json` yourself.

## Troubleshooting

- **`ccs: command not found` after installing.** Open a new terminal: the script added `~/.local/bin` to PATH in your shell's profile, and a terminal opened before that does not see it. If it is still not found, run `uv tool update-shell` and open a new terminal.
- **COST shows `—`.** The price table could not be downloaded (no internet, proxy) and none is cached yet, or the model is too new for the table. It fills in on a later run.
- **Old sessions are missing.** Claude Code already deleted them; see [Keep more history](#keep-more-history).
- **`ccs stat` says something is wrong.** See [Troubleshooting](docs/stat.md#troubleshooting) of the statistics.
- **"Folder … no longer exists".** The project folder was moved or deleted. The message shows the session ID, so you can still run `claude --resume <id>` from the new location.

## See also

[claude-code-statusline](https://github.com/linnykoleh/claude-code-statusline): a status line for Claude Code that
shows what every prompt costs, and why: context and the usage limits, the tools and subagents at work, and the tokens
and dollars of this session, this project and all your projects.

## Development

```bash
mise install            # uv and fzf
mise run test           # or: uv run --group dev pytest -q
mise run lint           # or: uv run --group dev ruff check .   (the code of ccs stat)
uv run ccs --list       # run from the checkout
uv run ccs stat         # the statistics, from the checkout
python demo/record.py   # re-record demo/ccs.svg on made-up sessions (needs tmux)
python demo/gif.py      # then demo/ccs.gif from its frames (needs Chrome and ffmpeg)
```

The code is in `src/ccs/`: `sessions.py` reads transcripts, `pricing.py` handles prices, `index.py` the cache, `cli.py` the list and fzf, `search.py` search, `launch.py` how a session is opened, and `stat/` is `ccs stat` ([its notes](docs/stat.md#development)). The command is `main` in `__init__.py`: it hands `ccs stat …` to `stat/cli.py` before the list's modules are loaded, and everything else to `cli.py`.
