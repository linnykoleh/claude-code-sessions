#!/usr/bin/env bash
# Install ccstat (statistics of your Claude Code usage) with one command:
#   curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-stats/main/install.sh | bash
# From a clone:  ./install.sh
# Uninstall:     ./install.sh --uninstall           (keeps the archive of your statistics)
#                ./install.sh --uninstall --purge   (also deletes the archive and the limit snapshots)
#
# What it does, on macOS or Linux, with nothing but curl and without sudo:
#   1. Installs uv if it is missing: with mise, else Homebrew, else uv's own installer into ~/.local/bin.
#   2. Installs the ccstat command with `uv tool install` into its own environment, with a Python that uv
#      downloads itself: neither Python nor git has to be on the computer.
#   3. Puts the folder of the ccstat command on PATH, if it is not there yet.
# Running it again upgrades ccstat to the latest version.
set -euo pipefail

ARCHIVE="https://github.com/linnykoleh/claude-code-stats/archive/refs/heads/main.tar.gz"
PACKAGE="ccstat"
USAGE="Usage: install.sh [--uninstall [--purge]]   (without an option it installs or upgrades ccstat)"

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
has()  { command -v "$1" >/dev/null 2>&1; }
# a uv that runs: mise's shim for uv is on PATH even where mise has no uv version for it to run
uv_ok() { uv --version >/dev/null 2>&1; }

uninstall=""; purge=""
for arg in "$@"; do
  case "$arg" in
    --uninstall) uninstall=1 ;;
    --purge) purge=1 ;;
    -h | --help) echo "$USAGE"; exit 0 ;;
    *) die "Unknown option: $arg. $USAGE" ;;
  esac
done
[ -z "$purge" ] || [ -n "$uninstall" ] || die "--purge goes with --uninstall. $USAGE"

ORIG_PATH="$PATH"   # the user's own PATH, to tell whether a new terminal finds what is installed here
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"   # where uv's installer puts uv
export PATH="$BIN:$PATH"
# tools installed by mise are reachable through its shims; $BIN stays first, so a uv installed there wins
if has mise; then export PATH="$BIN:$HOME/.local/share/mise/shims:$PATH"; fi

tool_version() {   # tool_version <package>: its version when uv has it installed, else nothing
  # awk reads the whole list: with pipefail, `uv tool list | grep -q` fails when grep stops reading early
  uv_ok || return 0
  uv tool list 2>/dev/null | awk -v p="$1" '$1 == p { sub(/^v/, "", $2); print $2 }' || true
}

version_ge() {   # version_ge 0.2.0 0.1.9: true when the first version is the same or newer
  awk -v a="$1" -v b="$2" 'BEGIN { split(a, x, "."); split(b, y, ".")
    for (i = 1; i <= 3; i++) { if (x[i] + 0 > y[i] + 0) exit 0; if (x[i] + 0 < y[i] + 0) exit 1 }
    exit 0 }'
}

if [ -n "$uninstall" ]; then
  if [ -n "$(tool_version "$PACKAGE")" ]; then
    if uv tool uninstall "$PACKAGE" >/dev/null 2>&1; then say "Removed ccstat"
    else warn "Could not remove ccstat. Remove it with: uv tool uninstall $PACKAGE"; fi
  fi
  rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/ccstat" && say "Removed the cache"
  data="${CCSTAT_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/ccstat}"
  if [ -n "$purge" ]; then
    rm -rf "$data" && say "Removed the archive and the limit snapshots ($data)"
  elif [ -d "$data" ]; then
    say "Kept the archive of your statistics in $data (remove it with --uninstall --purge)"
  fi
  if has ccstat; then warn "A ccstat command is still installed: $(command -v ccstat)"; fi
  say "uv was left installed."
  exit 0
fi

# 1. uv
install_uv() {
  if has mise && mise use -g uv@latest >/dev/null 2>&1 && hash -r && uv_ok; then say "uv: installed with mise"; return; fi
  if has brew && brew install uv >/dev/null 2>&1 && hash -r && uv_ok; then say "uv: installed with Homebrew"; return; fi
  has curl || die "curl is required to install uv. Install curl or uv (https://docs.astral.sh/uv/) and run this script again."
  say "uv: installing into $BIN"
  # UV_NO_MODIFY_PATH: the PATH is set up at the end, once, for uv and ccstat
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$BIN" UV_NO_MODIFY_PATH=1 sh >/dev/null \
    || die "Could not install uv. Install it manually (https://docs.astral.sh/uv/) and run this script again."
  hash -r
  uv_ok || die "uv was installed into $BIN but cannot be run from there."
}
if uv_ok; then say "uv: found"; else install_uv; fi

# 2. the ccstat command: from CCSTAT_REPO if set, else from this checkout if we are inside one, else from GitHub
src="$ARCHIVE"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd || true)"
if [ -n "${CCSTAT_REPO:-}" ]; then src="$CCSTAT_REPO"
elif [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$script_dir/pyproject.toml" ] \
    && grep -q "^name = \"$PACKAGE\"" "$script_dir/pyproject.toml"; then src="$script_dir"; fi
# uv's own Python, never the system one: macOS without its developer tools has only a stub of python3.
# An older uv has no --managed-python but takes --python-preference only-managed.
python_flags=(--python-preference only-managed)
case "$(uv tool install --help 2>/dev/null || true)" in *--managed-python*) python_flags=(--managed-python) ;; esac
before="$(tool_version "$PACKAGE")"
say "Installing ccstat from $src"
uv tool install --force --reinstall --quiet "${python_flags[@]}" "$src" \
  || die "Could not install ccstat from $src. Check the connection and run this script again."
after="$(tool_version "$PACKAGE")"
if [ -z "$before" ]; then say "Installed ccstat $after"
elif [ "$before" = "$after" ]; then say "ccstat $after reinstalled (already the latest version)"
elif version_ge "$after" "$before"; then say "Upgraded ccstat $before -> $after"
else say "Downgraded ccstat $before -> $after"; fi

# 3. PATH: a new terminal has to find ccstat, and uv when it was put into $BIN
on_path() {   # on_path <dir>: whether the user's own PATH has it, with or without a trailing slash
  case ":$ORIG_PATH:" in *":$1:"* | *":$1/:"*) return 0 ;; *) return 1 ;; esac
}
bin_dir="$(uv tool dir --bin 2>/dev/null || echo "$BIN")"
bin_dir="$(cd "$bin_dir" 2>/dev/null && pwd || echo "$bin_dir")"   # e.g. ~/.local/share/../bin is ~/.local/bin
new_terminal=""
if ! on_path "$bin_dir"; then
  # with the user's PATH: uv leaves the shell's profile alone when the folder is on the PATH of this script
  if out="$(PATH="$ORIG_PATH" "$(command -v uv)" tool update-shell 2>&1)"; then
    case "$out" in
      *"already in PATH"*) ;;   # it is, under another spelling of the same folder
      *) say "Added $bin_dir to PATH in your shell's profile"; new_terminal=1 ;;
    esac
  elif [[ "$out" == *"already up-to-date"* ]]; then   # added by an earlier run, in a terminal opened before it
    new_terminal=1
  else
    warn "$bin_dir is not on your PATH. Add it to PATH in your shell's profile, then open a new terminal."
  fi
fi
if [ "$(command -v uv)" = "$BIN/uv" ] && [ "$BIN" != "$bin_dir" ] && ! on_path "$BIN"; then
  warn "uv is in $BIN, which is not on your PATH. Add it to PATH in your shell's profile."
fi
if [ -n "$new_terminal" ]; then say "Done. Open a new terminal and run: ccstat"; else say "Done. Run: ccstat"; fi
