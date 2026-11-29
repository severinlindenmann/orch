#!/bin/sh
# orch installer (macOS / Linux): installs uv and tmux if missing, then orch.
# ORCH_REPO / ORCH_REF override the source (default: GitHub main).
# To leave: `orch uninstall` in a project (your tickets stay), then `uv tool uninstall orch-workspace`.
# ORCH_INSTALL_KIND=test|dev (given by the person running this installer) marks a test or dev install; default normal.
# Plain Python via uv is the whole install. No .exe or Mac app is downloaded or required (the orch Companion app is
# an optional, separate download).
set -eu
ORIG_PATH="$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv ..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  export PATH
fi
REPO="${ORCH_REPO:-https://github.com/severinlindenmann/orch}"
REF="${ORCH_REF:-main}"
R="${REPO%.git}"
# A ref is a plain git ref name: in a zip URL a '../' or '#' could reach another repository or folder.
case "$REF" in
  *..*|-*|/*|*.lock|*/|"") echo "'$REF' is not a branch, tag or commit name (check ORCH_REF)." >&2; exit 1 ;;
esac
# Any other character (newlines too: the "!" end mark keeps $(...) from dropping trailing ones)
if [ "$(printf '%s!' "$REF" | tr -d 'A-Za-z0-9._/-')" != "!" ]; then
  echo "'$REF' is not a branch, tag or commit name (check ORCH_REF)." >&2; exit 1
fi
if [ -d "$REPO" ]; then
  SPEC="$REPO/workspace"
else
  case "$R" in
    https://github.com/*) SPEC="$R/archive/$REF.zip#subdirectory=workspace" ;;  # a zip download: no git needed
    *) SPEC="git+$R@$REF#subdirectory=workspace" ;;
  esac
fi
KIND="${ORCH_INSTALL_KIND:-normal}"
case "$KIND" in
  normal|dev|test) ;;
  *) echo "ORCH_INSTALL_KIND must be normal, dev or test." >&2; exit 1 ;;
esac
# tmux-begin (workspace/tests/test_install_tmux.py runs this part alone)
# A helper's live terminal runs in tmux, so orch needs it on a Mac and on Linux (ORCH-2482). It is looked for on
# PATH and where Homebrew puts it; when it is missing it is installed with the package manager that is here
# (Homebrew, apt, dnf), else the install stops with one line that says how to get it.
# ORCH_INSTALL_LOOK (tests only) replaces the extra folders.
LOOK="${ORCH_INSTALL_LOOK-/opt/homebrew/bin:/usr/local/bin:/home/linuxbrew/.linuxbrew/bin}"
find_prog() { (PATH="$PATH:$LOOK"; command -v "$1" 2>/dev/null); }
as_admin() {  # root, or sudo when it needs no password or a person is there to type one
  if [ "$(id -u)" = 0 ]; then "$@"
  elif command -v sudo >/dev/null 2>&1 && { sudo -n true 2>/dev/null || [ -t 2 ]; }; then sudo "$@"
  else return 1
  fi
}
if ! find_prog tmux >/dev/null; then
  HOW="your package manager"
  if BREW="$(find_prog brew)" && [ "$(id -u)" != 0 ]; then
    HOW="brew install tmux"
    echo "Installing tmux (orch shows a helper's live terminal in it): $HOW"
    "$BREW" install tmux || true
  elif command -v apt-get >/dev/null 2>&1; then
    HOW="sudo apt-get install tmux"
    echo "Installing tmux (orch shows a helper's live terminal in it): $HOW"
    as_admin apt-get install -y tmux || { as_admin apt-get update && as_admin apt-get install -y tmux; } || true
  elif command -v dnf >/dev/null 2>&1; then
    HOW="sudo dnf install tmux"
    echo "Installing tmux (orch shows a helper's live terminal in it): $HOW"
    as_admin dnf install -y tmux || true
  elif [ "$(uname -s)" = Darwin ]; then
    HOW="Homebrew (https://brew.sh), then: brew install tmux"
  fi
  if ! find_prog tmux >/dev/null; then
    echo "orch needs tmux and could not install it here. Install it with $HOW. Then run this installer again." >&2
    exit 1
  fi
fi
# tmux-end
uv tool install --reinstall --refresh "$SPEC"
# The install record (orch-install.json) is written here, by this installer, into orch's own tool environment.
# No orch command writes it: an agent cannot make its own workspace a test or dev install.
TOOL_DIR="$(uv tool dir)/orch-workspace"
ROOT="$(cd "$TOOL_DIR" && pwd -P)"  # the real path of the tool environment: the record is valid only here
printf '{"kind": "%s", "root": "%s", "schema": "orch.install/1"}\n' "$KIND" "$ROOT" > "$TOOL_DIR/orch-install.json"
case "$KIND" in normal) ;; *) echo "*** $(echo "$KIND" | tr a-z A-Z) INSTALL: this orch is marked as a $KIND install. ***" ;; esac
BIN="$HOME/.local/bin"
# Put back the add-ons this machine had (the reinstall above drops them); nothing happens on a first install.
TOOL_BIN="$(uv tool dir --bin 2>/dev/null || echo "$BIN")"
# orch keeps its files in the account's home, never in $HOME. With only HOME changed (a test or a sandbox), the
# add-on step would write the real ~/.orch-tool, so it is skipped.
ACCOUNT_HOME="$(eval echo "~$(id -un)")"
if [ -z "${ORCH_HOME:-}" ] && [ "$(cd "$HOME" 2>/dev/null && pwd -P)" != "$(cd "$ACCOUNT_HOME" 2>/dev/null && pwd -P)" ]; then
  echo "Note: HOME is not your account's home, so your add-ons were not put back. Set ORCH_HOME, or run: orch update"
else
  "$TOOL_BIN/orch" update --after-install || echo "Note: your add-ons could not be installed again. Run: orch update"
fi
case "$(basename "${SHELL:-sh}")" in
  zsh)  RC="~/.zshrc";  LINE="export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
  bash) RC="~/.bashrc"; LINE="export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
  fish) RC="~/.config/fish/config.fish"; LINE="fish_add_path \$HOME/.local/bin" ;;
  *)    RC="your shell start file"; LINE="export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
esac
echo "orch is installed."
case ":$ORIG_PATH:" in
  *":$BIN:"*) echo "Open a new terminal, go to your project folder and run one of these:" ;;
  *)
    echo "Add this line to $RC, then open a new terminal:"
    echo "  $LINE"
    echo "Then go to your project folder and run one of these:"
    ;;
esac
echo "  orch init                  local tickets: enough to start"
echo "  orch init --recommended    the same, plus the dashboard (optional; asks first)"
