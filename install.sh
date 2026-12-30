#!/bin/sh
# orch installer (macOS / Linux): installs uv and tmux if missing, then orch.
# ORCH_REPO / ORCH_REF override the source (default: GitHub main).
# To leave: `orch uninstall` in a project (your tickets stay), then `uv tool uninstall orch-workspace`.
# ORCH_INSTALL_KIND=test|dev (given by the person running this installer) marks a test or dev install; default normal.
# Plain Python via uv is the whole install. No .exe or Mac app is downloaded or required (the orch Companion app is
# an optional, separate download).
set -eu
ORIG_PATH="$PATH"
# fetch-begin (workspace/tests/test_install_downloads.py runs this part alone)
# One download into a file; CODE is the answer (000: no answer). A lost connection, 408, 429 and 5xx pass by
# themselves: it asks again after 2, 4, 8 ... 64 seconds and says so (ORCH-6496; curl's own --retry is silent and gives
# up at a dropped connection). Any other answer, such as 404, counts at once.
fetch() {
  FETCH_WAIT=2
  while :; do
    FETCH_RC=0
    CODE="$(curl -sSL --connect-timeout 20 -o "$2" -w '%{http_code}' "$1")" || FETCH_RC=$?
    case "$FETCH_RC" in
      0) case "$CODE" in 408|429|5??) ;; *) return 0 ;; esac ;;
      5|6|7|16|18|28|35|52|55|56|92) CODE=000 ;;  # no connection, or it broke off
      *) CODE=000; return 0 ;;
    esac
    if [ "$FETCH_WAIT" -gt 64 ]; then return 0; fi
    FETCH_HOST="${1#https://}"
    echo "${FETCH_HOST%%/*} does not answer right now (answer $CODE). Trying again in $FETCH_WAIT seconds ..." >&2
    sleep "$FETCH_WAIT"
    FETCH_WAIT=$((FETCH_WAIT * 2))
  done
}
# fetch-end
# uv's own downloads (Python, orch, its packages): 7 tries again, about 2 minutes, not 3 in a few seconds.
UV_HTTP_RETRIES="${UV_HTTP_RETRIES:-7}"
export UV_HTTP_RETRIES
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv ..."
  # uv-begin: not `curl | sh`: there a failed download is an empty script that "succeeds" (ORCH-6239).
  UV_TMP="$(mktemp -d)"
  fetch https://astral.sh/uv/install.sh "$UV_TMP/install.sh"
  UV_RC=1
  UV_WAIT=2
  while [ "$CODE" = 200 ]; do
    UV_RC=0
    sh "$UV_TMP/install.sh" </dev/null 2>"$UV_TMP/log" || UV_RC=$?  # never the rest of a piped install.sh
    cat "$UV_TMP/log" >&2
    # uv's installer downloads uv with one try per address. Only a failed download is tried again, never a 404.
    if [ "$UV_RC" = 0 ] || [ "$UV_WAIT" -gt 64 ] || ! grep -q "failed to download" "$UV_TMP/log" ||
      grep -qiE "error:? 404" "$UV_TMP/log"; then break; fi
    echo "uv could not be downloaded right now. Trying again in $UV_WAIT seconds ..." >&2
    sleep "$UV_WAIT"
    UV_WAIT=$((UV_WAIT * 2))
  done
  rm -rf "$UV_TMP"
  if [ "$UV_RC" != 0 ]; then
    if [ "$CODE" = 200 ]; then WHY="exit code $UV_RC"; else WHY="answer $CODE from astral.sh"; fi
    echo "orch install stopped while setting up uv, the tool that installs orch ($WHY; its details are above). Next: install uv yourself from https://docs.astral.sh/uv/getting-started/installation/, then run the install line again." >&2
    exit 1
  fi
  # uv-end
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
# The same for the address (as install.ps1): a '#' or '?' in it would change what uv reads from the rest of the line.
if [ ! -d "$REPO" ]; then
  case "$R" in
    *[[:space:]\"\'\#\?]*) echo "'$R' is not a repository address (check ORCH_REPO)." >&2; exit 1 ;;
  esac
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
# tested-begin (workspace/tests/test_tested_versions.py runs this part alone)
# orch's packages come at the versions orch was tested with, not the newest on PyPI (ORCH-5187). An older orch has no
# such list, and an older uv can not read it: then uv picks the versions, and one line says so.
TESTED=""
TESTED_TMP=""
if [ -d "$REPO" ]; then
  if [ -f "$REPO/workspace/tested-versions.txt" ]; then TESTED="$REPO/workspace/tested-versions.txt"; fi
else
  case "$R" in
    https://github.com/*)
      TESTED_TMP="$(mktemp)"
      fetch "https://raw.githubusercontent.com/${R#https://github.com/}/$REF/workspace/tested-versions.txt" "$TESTED_TMP"
      # a sign-in page of a network answers 200 too: only a real list counts
      if [ "$CODE" = 200 ] && grep -qvE '^(#.*|[a-z0-9._-]+==[A-Za-z0-9.+!]+)?$' "$TESTED_TMP"; then CODE="200, not the list"; fi
      case "$CODE" in
        200) TESTED="$TESTED_TMP" ;;
        404) ;;
        *)
          rm -f "$TESTED_TMP"
          echo "orch install stopped: the list of tested package versions could not be downloaded from raw.githubusercontent.com (answer $CODE). Next: check the internet connection, then run the install line again." >&2
          exit 1 ;;
      esac ;;
  esac
fi
if [ -n "$TESTED" ] && ! uv tool install --help 2>/dev/null | grep -q -e --build-constraints; then TESTED=""; fi
# uv gives compiling 60 seconds, then takes the whole install back: a slow computer gets ten minutes (ORCH-6621)
export UV_COMPILE_BYTECODE_TIMEOUT="${UV_COMPILE_BYTECODE_TIMEOUT:-600}"
if [ -n "$TESTED" ]; then
  RC=0
  uv tool install --reinstall --refresh --compile-bytecode --constraints "$TESTED" --build-constraints "$TESTED" "$SPEC" || RC=$?
else
  echo "Note: no list of tested package versions could be used, so uv picks the newest ones."
  RC=0
  uv tool install --reinstall --refresh --compile-bytecode "$SPEC" || RC=$?
fi
if [ -n "$TESTED_TMP" ]; then rm -f "$TESTED_TMP"; fi
if [ "$RC" != 0 ]; then exit "$RC"; fi
# tested-end
# The install record (orch-install.json) is written here, by this installer, into orch's own tool environment.
# No orch command writes it: an agent cannot make its own workspace a test or dev install.
TOOL_DIR="$(uv tool dir)/orch-workspace"
ROOT="$(cd "$TOOL_DIR" && pwd -P)"  # the real path of the tool environment: the record is valid only here
printf '{"kind": "%s", "root": "%s", "schema": "orch.install/1"}\n' "$KIND" "$(printf '%s' "$ROOT" | sed 's/[\\"]/\\&/g')" > "$TOOL_DIR/orch-install.json"
case "$KIND" in normal) ;; *) echo "*** $(echo "$KIND" | tr a-z A-Z) INSTALL: this orch is marked as a $KIND install. ***" ;; esac
# Put back the add-ons this machine had (the reinstall above drops them); nothing happens on a first install.
TOOL_BIN="$(uv tool dir --bin 2>/dev/null || echo "$HOME/.local/bin")"
# The folder orch is really in: ~/.local/bin unless uv was told another one (UV_TOOL_BIN_DIR, XDG_BIN_HOME).
BIN="$TOOL_BIN"
# orch keeps its files in the account's home, never in $HOME. With only HOME changed (a test or a sandbox), the
# add-on step would write the real ~/.orch-tool, so it is skipped.
ACCOUNT_HOME="$(eval echo "~$(id -un)")"
if [ -z "${ORCH_HOME:-}" ] && [ "$(cd "$HOME" 2>/dev/null && pwd -P)" != "$(cd "$ACCOUNT_HOME" 2>/dev/null && pwd -P)" ]; then
  echo "Note: HOME is not your account's home, so your add-ons were not put back. Set ORCH_HOME, or run: orch update"
else
  "$TOOL_BIN/orch" update --after-install || echo "Note: your add-ons could not be installed again. Run: orch update"
fi
# path-begin
# PATH: offer to put orch's folder ($BIN, usually ~/.local/bin) on it. The line goes where a command run over ssh
# (`ssh host orch ...`) reads it too: ~/.profile (login shells) and, for bash, the top of ~/.bashrc, above Ubuntu's early return for
# non-interactive shells. ORCH_INSTALL_PATH=yes|no answers for a script; with no terminal and no answer it only prints.
# The usual folder is written as $HOME/.local/bin; another one by its full path, kept as one word inside the quotes.
case "$BIN" in
  "$HOME/.local/bin") DIR="\$HOME/.local/bin" ;;
  *) DIR="$(printf '%s' "$BIN" | sed 's/[\\"$`]/\\&/g')" ;;
esac
case "$(basename "${SHELL:-sh}")" in
  zsh)  SH=zsh;  RC="~/.zshrc";  LINE="export PATH=\"$DIR:\$PATH\"" ;;
  bash) SH=bash; RC="~/.bashrc"; LINE="export PATH=\"$DIR:\$PATH\"" ;;
  fish) SH=fish; RC="~/.config/fish/config.fish"; LINE="fish_add_path \"$DIR\"" ;;
  *)    SH=sh;   RC="your shell start file"; LINE="export PATH=\"$DIR:\$PATH\"" ;;
esac
MARK="# orch: PATH"
add_path() {
  case "$SH" in
    bash)
      touch "$HOME/.profile" "$HOME/.bashrc"
      grep -q "$MARK" "$HOME/.profile" || printf '\n%s\n%s\n' "$MARK" "$LINE" >> "$HOME/.profile"
      if ! grep -q "$MARK" "$HOME/.bashrc"; then
        { printf '%s\n%s\n' "$MARK" "$LINE"; cat "$HOME/.bashrc"; } > "$HOME/.bashrc.orch-new" \
          && cat "$HOME/.bashrc.orch-new" > "$HOME/.bashrc"; rm -f "$HOME/.bashrc.orch-new"
      fi ;;
    zsh)
      touch "$HOME/.zshenv"
      grep -q "$MARK" "$HOME/.zshenv" || printf '\n%s\n%s\n' "$MARK" "$LINE" >> "$HOME/.zshenv" ;;
    fish)
      mkdir -p "$HOME/.config/fish"; touch "$HOME/.config/fish/config.fish"
      grep -q "$MARK" "$HOME/.config/fish/config.fish" || printf '\n%s\n%s\n' "$MARK" "$LINE" >> "$HOME/.config/fish/config.fish" ;;
    *) return 1 ;;
  esac
}
echo "orch is installed."
PATH_DONE=no
case ":$ORIG_PATH:" in
  *":$BIN:"*) PATH_DONE=ok ;;
  *)
    ANSWER="${ORCH_INSTALL_PATH:-}"
    if [ -z "$ANSWER" ] && [ "$SH" != sh ] && [ -r /dev/tty ] && [ -t 1 ]; then
      printf "Add orch to your PATH, also for ssh commands (changes your shell start files)? [Y/n] "
      read -r ANSWER </dev/tty || ANSWER=n
      [ -n "$ANSWER" ] || ANSWER=yes
    fi
    case "$ANSWER" in
      [yY]|[yY][eE][sS]) if add_path; then PATH_DONE=yes; fi ;;
    esac ;;
esac
case "$PATH_DONE" in
  ok) echo "Open a new terminal, go to your project folder and run one of these:" ;;
  yes) echo "orch is on your PATH (also for ssh commands). Open a new terminal, go to your project folder and run one of these:" ;;
  *)
    echo "Add this line to $RC, then open a new terminal:"
    echo "  $LINE"
    echo "For commands run over ssh (ssh host orch ...) the line must also be in ~/.profile, and on Ubuntu"
    echo "above the early 'return' for non-interactive shells at the top of ~/.bashrc; otherwise they will not find orch."
    echo "Then go to your project folder and run one of these:"
    ;;
esac
# path-end
echo "  orch init                  local tickets: enough to start"
echo "  orch init --recommended    the same, plus the dashboard (optional; asks first)"
