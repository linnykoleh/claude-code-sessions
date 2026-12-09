#!/usr/bin/env bash
# Install ccs (Claude Code Sessions, and the statistics of your usage: ccs stat) with one command:
#   curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash
# From a clone:  ./install.sh
# Uninstall:     ./install.sh --uninstall           (or: curl ... | bash -s -- --uninstall; keeps the archive of
#                                                   your statistics)
#                ./install.sh --uninstall --purge   (also deletes the archive and the limit snapshots)
#
# What it does, on macOS or Linux, with nothing but curl and without sudo:
#   1. Installs uv and fzf if they are missing, and a newer fzf if it is older than ccs needs: with mise, else
#      Homebrew, else into ~/.local/bin (uv with its own installer, fzf from its GitHub releases).
#   2. Installs the ccs command with `uv tool install` into its own environment, with a Python that uv downloads
#      itself: neither Python nor git has to be on the computer.
#   3. Puts the folder of the ccs command on PATH, if it is not there yet.
# Running it again upgrades ccs to the latest version.
set -euo pipefail

ARCHIVE="https://github.com/linnykoleh/claude-code-sessions/archive/refs/heads/main.tar.gz"
FZF_MIN="0.74.5"   # the live list and sorting by a click (LIVE_FZF in src/ccs/cli.py)
PACKAGE="claude-code-sessions-cli"
OLD_PACKAGE="cc-sessions"   # the old package name; its ccs command would clash with the new one
USAGE="Usage: install.sh [--uninstall [--purge]]   (without an option it installs or upgrades ccs)"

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
BIN="$(printf '%s' "${XDG_BIN_HOME:-$HOME/.local/bin}" | tr -s /)"   # where uv's installer puts uv, and this script puts fzf
BIN="${BIN%/}"   # one spelling: HOME may end with a slash
export PATH="$BIN:$PATH"
MISE_SHIMS="${MISE_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/mise}/shims"
mise_active() {   # mise is set up in the user's shell, so a new terminal finds what it installs
  has mise || return 1
  [ -n "${MISE_SHELL:-}" ] && return 0
  case ":$ORIG_PATH:" in *":$MISE_SHIMS:"* | *":$MISE_SHIMS/:"* | *"mise/shims:"* | *"mise/shims/:"*) return 0 ;; esac
  return 1
}
# what mise installed is reachable through its shims, but only count it when a new terminal finds it too
# (--uninstall also needs a uv that only mise has); $BIN stays first, so what is installed there wins
if mise_active || [ -n "$uninstall" ]; then export PATH="$BIN:$MISE_SHIMS:$PATH"; fi

tool_version() {   # tool_version <package>: its version when uv has it installed, else nothing
  # awk reads the whole list: with pipefail, `uv tool list | grep -q` fails when grep stops reading early
  uv_ok || return 0
  uv tool list 2>/dev/null | awk -v p="$1" '$1 == p { sub(/^v/, "", $2); print $2 }' || true
}

provides() {   # provides <package> <command>: whether uv has the package installed with that command
  local commands
  commands="$(uv_ok && uv tool list 2>/dev/null | awk -v p="$1" '!/^- / { here = ($1 == p) } here && /^- / { print $2 }' || true)"
  case $'\n'"$commands"$'\n' in *$'\n'"$2"$'\n'*) return 0 ;; *) return 1 ;; esac
}

uninstall_tool() {   # uninstall_tool <package>: remove it with uv, also when its environment is broken and unlisted
  local out
  uv_ok || return 0
  if out="$(uv tool uninstall "$1" 2>&1)"; then say "Removed $1"
  else case "$out" in *"is not installed"*) ;; *) warn "Could not remove $1: $out" ;; esac; fi
}

remove_tool() {   # remove_tool <package> [message] [hint]: uninstall the package if uv has it
  [ -n "$(tool_version "$1")" ] || return 0
  if uv tool uninstall "$1" >/dev/null 2>&1; then say "${2:-Removed $1}"
  else warn "Could not remove $1. Remove it with: uv tool uninstall $1${3:-}"; fi
}

if [ -n "$uninstall" ]; then
  uninstall_tool "$PACKAGE"
  # cc-sessions on PyPI is another project: only the old package of ccs has a ccs command
  if provides "$OLD_PACKAGE" ccs; then remove_tool "$OLD_PACKAGE"; fi
  cache="${XDG_CACHE_HOME:-$HOME/.cache}/cc-sessions"
  if [ -e "$cache" ]; then rm -rf "$cache" && say "Removed the cache"; fi
  stat_cache="${XDG_CACHE_HOME:-$HOME/.cache}/ccstat"   # ccs stat's prices, HTML page and narrations
  if [ -e "$stat_cache" ]; then rm -rf "$stat_cache" && say "Removed the cache of the statistics"; fi
  data="${CCSTAT_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/ccstat}"   # ccs stat's archive and snapshots
  if [ -n "$purge" ]; then
    if [ -e "$data" ]; then rm -rf "$data" && say "Removed the archive of the statistics and the limit snapshots ($data)"; fi
  elif [ -d "$data" ]; then
    say "Kept the archive of your statistics in $data (remove it with --uninstall --purge)"
  fi
  if has ccs; then
    left="$(command -v ccs)"
    case "$(readlink "$left" 2>/dev/null || true)" in
      *"/uv/tools/$PACKAGE/"*) warn "uv could not be run, so ccs is still installed: $left. Once uv runs, remove it with: uv tool uninstall $PACKAGE" ;;
      *"/uv/tools/$OLD_PACKAGE/"*) warn "uv could not be run, so the old package is still installed: $left. Once uv runs, remove it with: uv tool uninstall $OLD_PACKAGE" ;;
      *"/pipx/venvs/$PACKAGE/"*) warn "ccs is also installed with pipx: $left. Remove it with: pipx uninstall $PACKAGE" ;;
      *) warn "Another program named ccs is still installed: $left" ;;
    esac
  fi
  say "uv and fzf were left installed."
  exit 0
fi

version_ge() {   # version_ge 0.75.0 0.74.5: true when the first version is the same or newer
  awk -v a="$1" -v b="$2" 'BEGIN { split(a, x, "."); split(b, y, ".")
    for (i = 1; i <= 3; i++) { if (x[i] + 0 > y[i] + 0) exit 0; if (x[i] + 0 < y[i] + 0) exit 1 }
    exit 0 }'
}

# 1. uv
install_uv() {
  if mise_active && mise use -g uv@latest >/dev/null 2>&1 && hash -r && uv_ok; then say "uv: installed with mise"; return; fi
  if has brew && brew install uv >/dev/null 2>&1 && hash -r && uv_ok; then say "uv: installed with Homebrew"; return; fi
  has curl || die "curl is required to install uv. Install curl or uv (https://docs.astral.sh/uv/) and run this script again."
  say "uv: installing into $BIN"
  # UV_NO_MODIFY_PATH: the PATH is set up at the end, once, for uv, fzf and ccs
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$BIN" UV_NO_MODIFY_PATH=1 sh >/dev/null \
    || die "Could not install uv. Install it manually (https://docs.astral.sh/uv/) and run this script again."
  hash -r
  uv_ok || die "uv was installed into $BIN but cannot be run from there."
}
if uv_ok; then say "uv: found"; else install_uv; fi

# fzf
fzf_version() { fzf --version 2>/dev/null | awk '{ print $1; exit }'; }
fzf_ok() { hash -r; has fzf && version_ge "$(fzf_version)" "$FZF_MIN"; }

install_fzf_binary() {   # the latest release from GitHub, into $BIN
  local os arch tag version tmp
  has curl || return 1
  case "$(uname -s)" in
    Darwin) os=darwin ;;
    Linux) os=linux ;;
    *) return 1 ;;
  esac
  case "$(uname -m)" in
    x86_64 | amd64) arch=amd64 ;;
    arm64 | aarch64) arch=arm64 ;;
    armv7*) arch=armv7 ;;
    *) return 1 ;;
  esac
  # the "latest" page redirects to the newest release's tag, e.g. .../releases/tag/v0.75.0
  tag="$(curl -fsSLI -o /dev/null -w '%{url_effective}' https://github.com/junegunn/fzf/releases/latest)" || return 1
  version="${tag##*/v}"
  tmp="$(mktemp -d)"
  if curl -fsSL "https://github.com/junegunn/fzf/releases/download/v$version/fzf-$version-${os}_$arch.tar.gz" \
      | tar -xzf - -C "$tmp" fzf; then
    mkdir -p "$BIN" && mv -f "$tmp/fzf" "$BIN/fzf" && chmod +x "$BIN/fzf"
  fi
  rm -rf "$tmp"
  [ -x "$BIN/fzf" ]
}

fzf_by_mise=""
if fzf_ok; then
  say "fzf: found $(fzf_version)"
else
  if has fzf; then say "fzf: $(fzf_version) is older than $FZF_MIN, installing a newer one"; fi
  # an old fzf in $BIN comes first on PATH: replace it there, or a newer one from mise or Homebrew stays behind it
  if [ "$(command -v fzf || true)" = "$BIN/fzf" ] && install_fzf_binary && fzf_ok; then say "fzf: installed $(fzf_version) into $BIN"
  elif mise_active && mise use -g fzf@latest >/dev/null 2>&1 && fzf_ok; then
    say "fzf: installed $(fzf_version) with mise"; fzf_by_mise=1
  elif has brew && { brew upgrade fzf || brew install fzf; } >/dev/null 2>&1 && fzf_ok; then
    say "fzf: installed $(fzf_version) with Homebrew"
  elif install_fzf_binary && fzf_ok; then say "fzf: installed $(fzf_version) into $BIN"
  elif has fzf; then
    warn "Could not install fzf $FZF_MIN or later; ccs works with fzf $(fzf_version), but its list does not refresh itself or sort by a click."
  elif ! has curl; then
    die "Could not install fzf: downloading it needs curl. Install curl or fzf (https://github.com/junegunn/fzf) and run this script again."
  else
    die "Could not install fzf. Install it manually (https://github.com/junegunn/fzf) and run this script again."
  fi
fi

# 2. the ccs command: from CCS_REPO if set, else from this checkout if we are inside one, else from GitHub
src="$ARCHIVE"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd || true)"
if [ -n "${CCS_REPO:-}" ]; then src="$CCS_REPO"
elif [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$script_dir/pyproject.toml" ] \
    && grep -q "^name = \"$PACKAGE\"" "$script_dir/pyproject.toml"; then src="$script_dir"; fi
# uv's own Python, never the system one: macOS without its developer tools has only a stub of python3.
# An older uv has no --managed-python but takes --python-preference only-managed.
python_flags=(--python-preference only-managed)
case "$(uv tool install --help 2>/dev/null || true)" in *--managed-python*) python_flags=(--managed-python) ;; esac
old=""   # cc-sessions on PyPI is another project: only the old package of ccs has a ccs command
if provides "$OLD_PACKAGE" ccs; then old=1; fi
before="$(tool_version "$PACKAGE")"
say "Installing ccs from $src"
uv tool install --force --reinstall --quiet "${python_flags[@]}" "$src" \
  || die "Could not install ccs from $src. Check the connection and run this script again."
after="$(tool_version "$PACKAGE")"
if [ -z "$before" ]; then say "Installed ccs $after"
elif [ "$before" = "$after" ]; then say "ccs $after reinstalled (already the latest version)"
elif ! version_ge "$before" "$after"; then say "Upgraded ccs $before -> $after"
elif ! version_ge "$after" "$before"; then say "Downgraded ccs $before -> $after"
else say "Changed ccs $before -> $after"; fi
if [ -n "$old" ]; then
  # only once the new package is in place, so that a failed install leaves the old one working. Removing a
  # package removes its command too, and the command is the same, so it is linked again.
  remove_tool "$OLD_PACKAGE" "Removed the old package $OLD_PACKAGE, now named $PACKAGE" \
    ", then run this script again (it takes the ccs command with it)"
  uv tool install --force --quiet "${python_flags[@]}" "$src" >/dev/null 2>&1 \
    || die "Could not link the ccs command again. Run this script again."
fi

# 3. PATH: a new terminal has to find ccs, and uv and fzf when they were put into $BIN
on_path() {   # on_path <dir>: whether the user's own PATH has it, with or without a trailing slash
  case ":$ORIG_PATH:" in *":$1:"* | *":$1/:"*) return 0 ;; *) return 1 ;; esac
}
bin_dir="$(uv tool dir --bin 2>/dev/null || echo "$BIN")"
bin_dir="$(cd "$bin_dir" 2>/dev/null && pwd || echo "$bin_dir")"   # e.g. ~/.local/share/../bin is ~/.local/bin
new_terminal=""
path_missing=""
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
    path_missing=1
  fi
fi
for tool in uv fzf; do
  if [ "$(command -v "$tool")" = "$BIN/$tool" ] && [ "$BIN" != "$bin_dir" ] && ! on_path "$BIN"; then
    warn "$tool is in $BIN, which is not on your PATH. Add it to PATH in your shell's profile."
  fi
done
# what a terminal will find: the user's own PATH, plus $bin_dir when it was just added to the profile. A macOS
# login zsh reads that line in ~/.zshenv before path_helper and ~/.zprofile put their folders in front of it.
if [ -z "$new_terminal" ]; then term_path="$ORIG_PATH"
elif [ "$(uname -s)" = Darwin ] && [ "${SHELL##*/}" = zsh ]; then term_path="$ORIG_PATH:$bin_dir"
else term_path="$bin_dir:$ORIG_PATH"; fi
# ccs uses the fzf that comes first on PATH: an older one there turns off its live list and sorting
term_fzf="$(PATH="$term_path" command -v fzf || true)"
case "$term_fzf" in */mise/installs/*) if [ -n "$fzf_by_mise" ]; then term_fzf=""; fi ;; esac   # mise's hook moves on
if [ -n "$term_fzf" ] && ! [ "$term_fzf" -ef "$(command -v fzf || true)" ]; then
  term_fzf_version="$("$term_fzf" --version 2>/dev/null | awk '{ print $1; exit }' || true)"
  if ! version_ge "${term_fzf_version:-0}" "$FZF_MIN"; then
    warn "fzf ${term_fzf_version:-of an unknown version} at $term_fzf comes first on your PATH, so ccs uses it and its list does not refresh itself or sort by a click. Remove it, or put $(dirname "$(command -v fzf)") before $(dirname "$term_fzf") on PATH."
  fi
fi
# another program named ccs, such as the npm package @kaitranntt/ccs: a terminal runs the one that comes first
# (a pipe, not < <(...): macOS /bin/sh, for `curl ... | sh`, has no process substitution)
{ PATH="$term_path" type -a -P ccs 2>/dev/null || true; } | while IFS= read -r other; do
  if ! [ "$other" -ef "$bin_dir/ccs" ]; then
    warn "Another program named ccs is installed: $other. A terminal runs the one that comes first on PATH (see: type -a ccs)."
    break
  fi
done
first_ccs="$(PATH="$term_path" command -v ccs || true)"
if [ -n "$path_missing" ]; then say "Done. Run: PATH=\"$bin_dir:\$PATH\" ccs"   # fzf may be in that folder too
elif [ -z "$new_terminal" ] && [ -n "$first_ccs" ] && ! [ "$first_ccs" -ef "$bin_dir/ccs" ]; then say "Done. Run: $bin_dir/ccs"
elif [ -n "$new_terminal" ]; then say "Done. Open a new terminal and run: ccs"
else say "Done. Run: ccs"; fi
