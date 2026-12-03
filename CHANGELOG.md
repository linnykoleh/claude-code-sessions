# Changelog

## 0.1.0 (2026-12-03)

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
