#!/usr/bin/env bash
# Install ccs (Claude Code Sessions) with one command:
#   curl -fsSL https://raw.githubusercontent.com/linnykoleh/claude-code-sessions/main/install.sh | bash
# From a clone:  ./install.sh
# Uninstall:     ./install.sh --uninstall   (or: curl ... | bash -s -- --uninstall)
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
REPO="${CCS_REPO:-$ARCHIVE}"
FZF_MIN="0.74.5"   # the live list and sorting by a click (LIVE_FZF in src/ccs/cli.py)

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33mwarning:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }
has()  { command -v "$1" >/dev/null 2>&1; }

ORIG_PATH="$PATH"   # the user's own PATH, to tell whether a new terminal finds what is installed here
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"   # where uv's installer puts uv, and this script puts fzf
export PATH="$BIN:$PATH"
# tools installed by mise are reachable through its shims
if has mise; then export PATH="$HOME/.local/share/mise/shims:$PATH"; fi

PACKAGE="claude-code-sessions-cli"
OLD_PACKAGE="cc-sessions"   # the old package name; its ccs command would clash with the new one

remove_tool() {   # remove_tool <package>: uninstall it if uv has it
  if has uv && uv tool list 2>/dev/null | grep -q "^$1 "; then
    uv tool uninstall "$1" >/dev/null 2>&1 && say "Removed $1"
  fi
}

if [ "${1:-}" = "--uninstall" ]; then
  remove_tool "$PACKAGE"
  remove_tool "$OLD_PACKAGE"
  rm -rf "${XDG_CACHE_HOME:-$HOME/.cache}/cc-sessions" && say "Removed the cache"
  say "uv and fzf were left installed."
  exit 0
fi

has curl || die "curl is required. Install it and run this script again."

version_ge() {   # version_ge 0.75.0 0.74.5: true when the first version is the same or newer
  awk -v a="$1" -v b="$2" 'BEGIN { split(a, x, "."); split(b, y, ".")
    for (i = 1; i <= 3; i++) { if (x[i] + 0 > y[i] + 0) exit 0; if (x[i] + 0 < y[i] + 0) exit 1 }
    exit 0 }'
}

# 1. uv
install_uv() {
  if has mise && mise use -g uv@latest >/dev/null 2>&1 && hash -r && has uv; then say "uv: installed with mise"; return; fi
  if has brew && brew install uv >/dev/null 2>&1 && hash -r && has uv; then say "uv: installed with Homebrew"; return; fi
  say "uv: installing into $BIN"
  # UV_NO_MODIFY_PATH: the PATH is set up at the end, once, for uv, fzf and ccs
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$BIN" UV_NO_MODIFY_PATH=1 sh >/dev/null \
    || die "Could not install uv. Install it manually (https://docs.astral.sh/uv/) and run this script again."
  hash -r
  has uv || die "uv was installed into $BIN but cannot be run from there."
}
if has uv; then say "uv: found"; else install_uv; fi

# fzf
fzf_version() { fzf --version 2>/dev/null | awk '{ print $1; exit }'; }
fzf_ok() { hash -r; has fzf && version_ge "$(fzf_version)" "$FZF_MIN"; }

install_fzf_binary() {   # the latest release from GitHub, into $BIN
  local os arch tag version tmp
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

if fzf_ok; then
  say "fzf: found $(fzf_version)"
else
  if has fzf; then say "fzf: $(fzf_version) is older than $FZF_MIN, installing a newer one"; fi
  if has mise && mise use -g fzf@latest >/dev/null 2>&1 && fzf_ok; then say "fzf: installed $(fzf_version) with mise"
  elif has brew && { brew upgrade fzf || brew install fzf; } >/dev/null 2>&1 && fzf_ok; then
    say "fzf: installed $(fzf_version) with Homebrew"
  elif install_fzf_binary && fzf_ok; then say "fzf: installed $(fzf_version) into $BIN"
  elif has fzf; then
    warn "Could not install fzf $FZF_MIN or later; ccs works with fzf $(fzf_version), but its list does not refresh itself or sort by a click."
  else
    die "Could not install fzf. Install it manually (https://github.com/junegunn/fzf) and run this script again."
  fi
fi

# 2. the ccs command: from this checkout if we are inside one, otherwise from GitHub
src="$REPO"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]:-.}")" 2>/dev/null && pwd || true)"
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$script_dir/pyproject.toml" ]; then src="$script_dir"; fi
# uv's own Python, never the system one: macOS without its developer tools has only a stub of python3
python_flags=()
if uv tool install --help 2>/dev/null | grep -q -- '--managed-python'; then python_flags=(--managed-python); fi
remove_tool "$OLD_PACKAGE"
installed_version() { uv tool list 2>/dev/null | awk -v p="$PACKAGE" '$1 == p { sub(/^v/, "", $2); print $2 }'; }
before="$(installed_version)"
say "Installing ccs from $src"
uv tool install --force --reinstall --quiet ${python_flags[@]+"${python_flags[@]}"} "$src"
after="$(installed_version)"
if [ -z "$before" ]; then say "Installed ccs $after"
elif [ "$before" = "$after" ]; then say "ccs $after reinstalled (already the latest version)"
else say "Upgraded ccs $before -> $after"; fi

# 3. PATH: a new terminal has to find ccs, and fzf when it was put into $BIN
on_path() { case ":$ORIG_PATH:" in *":$1:"*) return 0 ;; *) return 1 ;; esac; }
bin_dir="$(uv tool dir --bin 2>/dev/null || echo "$BIN")"
new_terminal=""
if ! on_path "$bin_dir"; then
  # with the user's PATH: uv leaves the shell's profile alone when the folder is on the PATH of this script
  if out="$(PATH="$ORIG_PATH" "$(command -v uv)" tool update-shell 2>&1)"; then
    say "Added $bin_dir to PATH in your shell's profile"
    new_terminal=1
  elif [[ "$out" == *"already up-to-date"* ]]; then   # added by an earlier run, in a terminal opened before it
    new_terminal=1
  else
    warn "$bin_dir is not on your PATH. Add it to PATH in your shell's profile, then open a new terminal."
  fi
fi
if [ "$(command -v fzf)" = "$BIN/fzf" ] && [ "$BIN" != "$bin_dir" ] && ! on_path "$BIN"; then
  warn "fzf is in $BIN, which is not on your PATH. Add it to PATH in your shell's profile."
fi
if [ -n "$new_terminal" ]; then say "Done. Open a new terminal and run: ccs"; else say "Done. Run: ccs"; fi
