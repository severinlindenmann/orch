"""Add-ons (contracts/addon-manifest.md): discovery, install, activation, dispatch, orch update.

The core knows no add-on by name. An add-on is a Python package with an `orch-addon.toml` and an entry point
`<name> = "<module>"` in the group `orch.addons`. Discovery reads the manifest file next to the package
(`importlib.util.find_spec`, top-level only) and never imports or runs add-on code.

Two steps: install (per machine, `~/.orch-tool/addons.json`, uv tool env) and activation (per workspace,
`.orch/addons.json`, written only by `orch addon add|remove`). Only an active add-on gets its command, skill,
AGENTS block, tab and background process. Leftover files or ext data never activate anything.
"""

from __future__ import annotations

import contextlib
import contextvars
import copy
import fnmatch
import hashlib
import importlib.util
import json
import math
import os
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from orch import fields, procs, skillrender, skills, term
from orch.errors import Refused

DEFAULT_REPO = "https://github.com/severinlindenmann/orch"
MANIFEST = "orch-addon.toml"
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,31}\Z")
MODULE_RE = re.compile(r"^[a-z_][a-z0-9_]*\Z")
PATH_RE = re.compile(r"^(?!/)(?!.*\.\.)[A-Za-z0-9_./-]{1,200}\Z")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+\Z")
# Names an add-on may never take: core commands (same list as contracts/addon-manifest.schema.json).
RESERVED = frozenset(
    "orch core ticket check log ask answer ref ext wait addon addons update init publish relay config help "
    "version view start stop restart status run needs counts agents record job secret conn screen "
    "type".split()
)
ICONS = frozenset(
    "clock calendar inbox list chart bell book globe link check star box chat folder user bolt "
    "target hammer cloud share users spark monitor".split()
)
FORMATS = frozenset({"text", "time", "cron-human", "chips", "yes-no", "open-page"})
GITIGNORE_RE = re.compile(r"(?!/)(?![A-Za-z]:)(?!.*\.\.)(?!.*\\)[A-Za-z0-9_./* -]{1,200}")
SWITCH_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")  # before_start_required: a key of its config table
PAGE_PATH_RE = re.compile(r"/[A-Za-z0-9_./-]{0,200}")
TOP_KEYS = frozenset(
    "schema orch_api name version description run skill agents_block ticket_ext background dashboard "
    "ticket_view recommended gitignore runs_agents requires needs leave page ticket_links "
    "ticket_fields acts ticket_ext_inert selfcheck setup_check checks_own_stop before_start docs "
    "before_start_required before_answer ticket_text "
    "api-credits setup run_card event_formats merge_queue chat_notes about permissions min_orch "
    "home_card ticket_panel commands outside_workspace rule_area starts_waiting reads_record "
    "read_commands watch manager_task replaces mcp_server".split()
)
# [permissions] (ORCH-4320): what an add-on says it uses outside its own folder, shown on the add card and
# marked when an update adds one. Declared, not enforced: an add-on runs as the person.
PERMISSION_KINDS = ("network", "reads", "programs", "secrets")
MIN_ORCH_RE = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}(\.[0-9]{1,4})?")
# [about] (ORCH-4149): how Settings shows the add-on: its group on the Settings home, what the workspace
# can do while it is on, what is missing while it is not, and who turns it on. Plain words; the page never
# names add-ons.
ABOUT_GROUPS = ("helper", "tickets", "share", "safe", "computer")
EXT_SCHEMA_MAX = 32 * 1024
# Built-in add-ons that ship inside the orch package (orch/builtin/<name>/orch-addon.toml): always installed,
# off until `orch addon add <name>`; their commands are parsed by the core CLI. No other add-on may take
# these names (they stay in RESERVED).
CORE_ADDONS = ("publish", "relay")


def _shipped_names() -> tuple[str, ...]:
    """The add-ons that ship in this repo's workspace-addons/ and are installed on `orch addon add <name>`.
    The names come from the generated catalog shipped_addons.json (scripts/gen_shipped_addons.py lists
    workspace-addons/), never from a list in the code."""
    try:
        data = json.loads(
            (Path(__file__).resolve().parent / "shipped_addons.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return ()
    return (
        tuple(sorted(n for n in data if isinstance(n, str) and NAME_RE.match(n)))
        if isinstance(data, dict)
        else ()
    )


SHIPPED_ADDONS = _shipped_names()


def _named_like_page(source: str) -> str | None:
    """The shipped add-on a person means by the name its page shows ("live" is focus), else None."""
    if source in SHIPPED_ADDONS:
        return None
    try:
        data = json.loads(
            (Path(__file__).resolve().parent / "shipped_addons.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    word = source.strip().lower()
    return next(
        (n for n, m in data.items() if str((m.get("dashboard") or {}).get("label", "")).lower() == word),
        None,
    )


def _marketplace() -> dict[str, dict]:
    """orch's own marketplace index (ORCH-4319): {name: {tier, why, suggested?}} for every add-on orch
    ships. Generated from marketplace/orch-marketplace.toml into marketplace.json (gen_shipped_addons.py)."""
    try:
        data = json.loads((Path(__file__).resolve().parent / "marketplace.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {n: e for n, e in data.items() if isinstance(e, dict)} if isinstance(data, dict) else {}


MARKETPLACE = _marketplace()
# How a tier reads in `orch addon list` and the dashboard. An add-on that is not in the index (from a
# folder) has none.
TIER_LABELS = {"built-in": "Built in", "orch": "From orch"}


def tier_of(name: str) -> dict:
    """{tier, why, suggested} of a shipped add-on from the index; {} for one orch does not ship."""
    e = MARKETPLACE.get(name) or {}
    if e.get("tier") not in TIER_LABELS:
        return {}
    return {"tier": e["tier"], "why": str(e.get("why") or ""), "suggested": e.get("suggested") is True}


# Add-ons orch shipped once and took away (owner: Sheets 14 Dec, ORCH-4130; Context 22 Dec, ORCH-4745).
# A workspace that still lists one loses it on update (_retire_removed): its skill and its block in the
# instruction files go and it leaves the workspace's add-on list. The person's own files (the sheets/ folder)
# and the add-on's folder under .orch/addons (Context's saved items) stay as they are, out of git. One whose
# parts went into other add-ons (Insights, ORCH-4795) is named in their manifests (`[replaces.<name>]`,
# addonmoved.py).
REMOVED_ADDONS = ("context", "insights", "sheets")


# ---------------------------------------------------------------- sources


def _install_origin() -> dict:
    """Where this orch was installed from (PEP 610 direct_url.json written by uv): a git URL and ref, or a
    folder. Add-ons and `orch update` install from the SAME place, so an install from a branch stays on it.
    Editable dev installs and anything unreadable give {} (the defaults). Tests replace this."""
    from importlib.metadata import PackageNotFoundError, distribution

    try:
        d = json.loads(distribution("orch-workspace").read_text("direct_url.json") or "{}")
    except (PackageNotFoundError, OSError, ValueError):
        return {}
    url, sub = d.get("url"), d.get("subdirectory") or ""
    if not isinstance(url, str):
        return {}
    if isinstance(d.get("archive_info"), dict) and sub == "workspace":
        m = _GITHUB_ZIP.match(url)
        return {"repo": m["repo"], "ref": m["ref"]} if m else {}
    vcs = d.get("vcs_info")
    if isinstance(vcs, dict) and vcs.get("vcs") == "git" and sub == "workspace":
        out = {"repo": url}
        if isinstance(vcs.get("requested_revision"), str):
            out["ref"] = vcs["requested_revision"]
        return out
    di = d.get("dir_info")
    if isinstance(di, dict) and not di.get("editable") and url.startswith("file://"):
        from urllib.parse import urlparse
        from urllib.request import url2pathname

        folder = Path(url2pathname(urlparse(url).path))
        if folder.name == "workspace" and folder.is_absolute() and folder.parent.is_dir():
            return {"repo": str(folder.parent), "local": True}
    return {}


_LOCAL_ADD_PROVEN: str | None = None  # the content hash a person allowed (op addon.add_local), while inside


@contextlib.contextmanager
def trusted_local_add(content_hash: str):
    """Inside the person's hand-off (op `addon.add_local`, proof verified for THIS content hash): the folder
    add installs from the snapshot with that hash, never from the live folder."""
    global _LOCAL_ADD_PROVEN
    prev, _LOCAL_ADD_PROVEN = _LOCAL_ADD_PROVEN, content_hash
    try:
        yield
    finally:
        _LOCAL_ADD_PROVEN = prev


def guarded_home_of(root: Path) -> Path:
    from orch import home as orch_home

    return orch_home.guarded_home(root)


def prepare_local_add(root: Path, folder: Path) -> dict:
    """Request time: snapshot the folder into the guarded home. Returns {hash, short, path, snapshot}; the
    hand-off card shows `path` and `short`, the proof's target is `hash` (local_add_target)."""
    from orch import addonsnap

    return addonsnap.snapshot(root, Path(folder).expanduser())


def local_add_target(root: Path, folder: Path) -> str:
    """The proof target of `addon.add_local`: the content hash of the folder's snapshot."""
    return prepare_local_add(root, folder)["hash"]


def _entry_snapshot_ok(e: dict) -> bool:
    from orch import addonsnap

    h = e.get("hash")
    return (
        isinstance(h, str)
        and addonsnap.is_allowed(Path(e["source"]), h)
        and addonsnap.verify(Path(e["source"]), h)
    )


def _local_add_ok() -> bool:
    """Code from a folder runs inside orch's own tool environment (every orch process, page servers too):
    only a dev or test install, or a person's hand-off, may put it there."""
    from orch import home as orch_home

    return _LOCAL_ADD_PROVEN is not None or orch_home.install_kind() in ("dev", "test")


def _env_source_ok() -> bool:
    """ORCH_REPO / ORCH_REF choose where code is installed from: an agent could aim them at its own code. They
    count only on a dev or test install, never on a normal one (a person's update uses the source shown on
    its card)."""
    from orch import home as orch_home

    return orch_home.install_kind() in ("dev", "test")


def _src_env(name: str) -> str | None:
    return os.environ.get(name) if _env_source_ok() else None


_NOTES_SHOWN: set[str] = set()


def ignored_source_note() -> str | None:
    """Plain words for a person whose ORCH_REPO / ORCH_REF are set but not honoured on this install."""
    if _env_source_ok() or not (os.environ.get("ORCH_REPO") or os.environ.get("ORCH_REF")):
        return None
    return "Note: ORCH_REPO / ORCH_REF are ignored on this install; orch installs from its official source."


# Where this orch came from, in the words a person sees: a Release (the official source's "main") or a
# Development build (any other branch, repository or folder). `orch update --to` switches between the two.
RELEASE_REF = "main"
DEVELOP_REF = "develop"
BUILDS = {"release": RELEASE_REF, "development": DEVELOP_REF}
_SWITCH_TO: str | None = (
    None  # set by `orch update --to <build>` for this one update: the official source at that ref
)


_SWITCH_REPO: str | None = None  # set with _SWITCH_TO when going back to a release: stay on this source


def switch_to(build: str) -> None:
    """`orch update --to release|development|<N>`. A build: this update installs from the official
    source at that build's branch (never from ORCH_REPO / ORCH_REF or a folder). uv records the new source, so
    every later update and add-on stays on it. A release number: see go_back_to."""
    global _SWITCH_TO, _SWITCH_REPO
    if build in BUILDS:
        _SWITCH_TO, _SWITCH_REPO = BUILDS[build], None
        _unpin()
        return
    from orch import updateinfo

    v = updateinfo.as_version(build)
    if v is not None and isinstance(build, str) and not build.startswith("0"):
        go_back_to(v)
        return
    raise Refused("Choose release, development or a release number (for example: orch update --to 32).")


def _pin_path() -> Path:
    return home() / "pinned.json"


def _unpin() -> None:
    try:
        _pin_path().unlink(missing_ok=True)
    except OSError:
        pass


@contextlib.contextmanager
def hold_as_before_on_failure():
    """Around an update that may leave, change or begin a hold (switch_to, leave_pin_if_newer): they write
    the hold before the install runs. When that install fails, orch is still what it was, so the hold is put
    back as it was: a held release stays held (without its hold it would count as a development build that
    never sees an update again), and a go-back that did not happen leaves no hold. When the install itself
    worked and only a step after it failed (the recorded install source changed), the hold stays as this
    update wrote it: orch IS the new build then. On Windows the install finishes after this command; a
    failure there is not seen here."""
    try:
        before = _pin_path().read_text(encoding="utf-8")
    except (OSError, ValueError):
        before = None
    source = _install_origin().get("ref")
    try:
        yield
    except BaseException:
        try:
            if _install_origin().get("ref") != source:
                pass  # the install happened: what the update wrote fits the orch that is in place now
            elif before is None:
                _pin_path().unlink(missing_ok=True)
            else:
                _write_atomic(_pin_path(), before)
        except OSError:
            pass
        raise


def pinned() -> dict | None:
    """{"release", "sha", "left", "repo"} while this install is held at a release it went back to (the
    install source's ref is that release's commit), else None. A pin whose commit is no longer the source's
    ref is stale and does not count."""
    try:
        d = json.loads(_pin_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    from orch import updateinfo

    sha, rel, left = _sha_or_none(d.get("sha")), updateinfo.as_version(d.get("release")), d.get("left")
    if not sha or rel is None or not isinstance(d.get("repo"), str):
        return None
    try:
        if ref() != sha:
            return None
    except Refused:
        return None
    left = updateinfo.as_version(left)
    return {"release": rel, "sha": sha, "left": left if left is not None else rel, "repo": d["repo"]}


def go_back_to(number: int | str) -> None:
    """`orch update --to <N>`: this update installs release N of the current install source (the commit of
    its release merge) and holds it there: later updates stay on N until a release newer than the one left
    is out (leave_pin_if_newer). A folder source has no releases to go back to."""
    global _SWITCH_TO, _SWITCH_REPO
    from orch import updateinfo

    r = repo()
    if _is_local(r):
        raise Refused("This orch is installed from a folder: it has no releases to go back to.")
    line = updateinfo.release_line()
    if line is None:
        raise Refused("Could not read the list of releases (no network?). Try again in a moment.")
    sha = dict(line).get(updateinfo.as_version(number))
    if not sha:
        have = ", ".join(str(n) for n, _ in line[:5]) or "none"
        raise Refused(f"Release {number} was not found. The newest releases are: {have}.")
    current = updateinfo.installed()["release"]
    held = pinned()
    if current is None and not held and line:
        current = line[0][0]  # no release recorded for this install: it leaves the newest one that is out
    left = max((x for x in (current, held and held["left"], number) if x), key=updateinfo.vkey)
    _SWITCH_TO, _SWITCH_REPO = sha, r
    _write_atomic(_pin_path(), json.dumps({"release": number, "sha": sha, "left": left, "repo": r}))


def leave_pin_if_newer() -> tuple[str, str | None]:
    """Before a plain update: ('free', None) when nothing is held; ('leave', text) when a release newer than
    the one this install went back from is out (this update takes the release branch again); ('stay', text)
    when not (or unknown): the update then does nothing."""
    global _SWITCH_TO, _SWITCH_REPO
    from orch import updateinfo

    held = pinned()
    if not held:
        return "free", None
    line = updateinfo.release_line()
    newest = line[0][0] if line else None
    if newest is not None and updateinfo.vkey(newest) > updateinfo.vkey(held["left"]):
        _SWITCH_TO, _SWITCH_REPO = RELEASE_REF, held["repo"]
        _unpin()
        return "leave", f"Release {newest} is out: leaving release {held['release']}."
    why = "no newer release is out yet" if line is not None else "could not check for a newer release"
    return "stay", (
        f"Staying on orch {held['release']}: you went back from {held['left']} and {why}. "
        f"Take the newest release again with: orch update --to release"
    )


def build() -> str:
    """'release' when orch comes from the official source's release branch, else 'development'. Read from the
    source uv recorded at install time (direct_url.json), so it holds for every install path."""
    try:
        r, f = repo(), ref()
    except Refused:
        return "development"
    if _SWITCH_TO is None and not _install_origin():
        from orch import home as orch_home

        if orch_home._source_tree():  # an editable checkout: no install source at all
            return "development"
    if _is_local(r) or r.removesuffix(".git").rstrip("/") != DEFAULT_REPO:
        return "development"
    if f != RELEASE_REF and pinned():
        return "release"  # held at an earlier release of the official source
    return "release" if f == RELEASE_REF else "development"


def repo() -> str:
    if _SWITCH_TO is not None:
        return _SWITCH_REPO or DEFAULT_REPO
    return _src_env("ORCH_REPO") or _install_origin().get("repo") or DEFAULT_REPO


_REF_OK = re.compile(r"[A-Za-z0-9._/-]+")


def ref() -> str:
    """The branch, tag or commit to install. Checked like a git ref name: in a zip URL a '../' or '#' could
    point at another repository or folder (git+ took it as a revision only)."""
    r = _SWITCH_TO or _src_env("ORCH_REF") or _install_origin().get("ref") or RELEASE_REF
    if not _REF_OK.fullmatch(r) or ".." in r or r.startswith(("-", "/")) or r.endswith((".lock", "/")):
        raise Refused(f"'{r}' is not a branch, tag or commit name orch can install from (check ORCH_REF).")
    return r


def _is_local(r: str) -> bool:
    """A source is a folder ONLY when ORCH_REPO is set explicitly to an absolute existing folder, or orch
    itself was installed from that folder. The default GitHub URL is never a path (a relative folder named
    like it must not count)."""
    if _SWITCH_TO is not None:
        return False  # a switch always installs from the official source
    if _src_env("ORCH_REPO") is not None:
        return r == os.environ["ORCH_REPO"] and Path(r).is_absolute() and Path(r).is_dir()
    o = _install_origin()
    return bool(o.get("local")) and r == o["repo"] and Path(r).is_dir()


def _origin_commit() -> str | None:
    """The commit uv recorded for a git install (direct_url.json vcs_info.commit_id), else None."""
    from importlib.metadata import PackageNotFoundError, distribution

    try:
        d = json.loads(distribution("orch-workspace").read_text("direct_url.json") or "{}")
    except (PackageNotFoundError, OSError, ValueError):
        return None
    vcs = d.get("vcs_info") if isinstance(d, dict) else None
    return _sha_or_none(vcs.get("commit_id")) if isinstance(vcs, dict) else None


# A GitHub source zip (what spec() installs), as uv records it: .../archive/[refs/heads/|refs/tags/]<ref>.zip
_GITHUB_ZIP = re.compile(
    r"^(?P<repo>https://github\.com/[^/]+/[^/]+)/archive/(?:refs/(?:heads|tags)/)?(?P<ref>.+)\.zip$"
)


def spec(subdir: str) -> str:
    """What uv installs, named for a remote source. GitHub sources come as a zip download, so no git is
    needed: Windows PCs often have none, and their users may not be allowed to install it. Other hosts keep
    git."""
    r = repo()
    if _is_local(r):
        return str((Path(r) / subdir).resolve())
    r = r.removesuffix(".git")
    if any(c.isspace() or c in "\"'#?" for c in r):
        raise Refused(f"'{r}' is not a repository address orch can install from (check ORCH_REPO).")
    # Named ("orch-x @ url"): core and add-ons share one zip and differ only in #subdirectory, and uv 0.12
    # keys an unnamed URL without it, so every --with add-on was taken for orch-workspace (ORCH-871). Each
    # package is named orch-<folder> (test_builtin_package_names_match_spec).
    name = f"orch-{subdir.rstrip('/').rsplit('/', 1)[-1]}"
    if r.startswith("https://github.com/"):
        return f"{name} @ {r}/archive/{ref()}.zip#subdirectory={subdir}"
    return f"{name} @ git+{r}@{ref()}#subdirectory={subdir}"


def real_home() -> Path:
    """The user's home from the account database on POSIX (not $HOME, which a project .envrc can set); on
    Windows from the process token (not %USERPROFILE%, HOMEDRIVE or HOMEPATH, which a process can set)."""
    from orch import winacl

    if winacl._windows():
        return Path(winacl.profile_dir())
    try:
        import pwd

        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError):
        return Path.home()


def _fold(p: Path) -> Path:
    return Path(str(p).casefold())  # macOS volumes ignore case: /Users/X and /users/x are one folder


def _is_under(h: Path, base: Path) -> bool:
    for a, b in ((h, base), (_fold(h), _fold(base))):
        try:
            a.relative_to(b)
            return True
        except ValueError:
            pass
    return False


def _same(a: Path, b: Path) -> bool:
    return a == b or _fold(a) == _fold(b)


def _untrusted_rule(h: Path, root: Path | None = None) -> str | None:
    """Why ORCH_HOME is not trusted (None = trusted): it counts only under the user's real home, outside the
    current folder and the workspace, and with no .orch, .agents or .git in any folder from it up to home (a
    repo .envrc could aim it higher)."""
    top = real_home().resolve()
    if _same(h, top):
        return "home-itself"  # the tool's files would lie loose in ~
    for name, base in (("cwd", Path.cwd().resolve()), *([("workspace", root.resolve())] if root else [])):
        if _is_under(h, base):
            return name  # inside the current folder or the workspace
    try:
        h.relative_to(top)
    except ValueError:
        return "outside-home"
    for p in (h, *h.parents):
        if p == top:
            break
        if any((p / m).exists() for m in (".orch", ".agents", ".git")):
            return "marker-folder"
    return None


_TRACE_MAX = 256 * 1024


def _trace_command() -> str:
    """The program name and up to two leading words that are real orch subcommands ("orch addon list"),
    checked against orch's own parser. Anything else (values, free text, another program's arguments when
    orch runs inside it) is never logged: it can hold secrets."""
    words = [os.path.basename(sys.argv[0] or "?")[:40]]
    try:
        import argparse

        from orch import cli

        p = cli.build_parser(helps=False)
        for a in sys.argv[1:3]:
            sub = next((x for x in p._actions if isinstance(x, argparse._SubParsersAction)), None)
            if sub is None or a not in sub.choices:
                break
            words.append(a)
            p = sub.choices[a]
    except Exception:  # noqa: BLE001 - the program name alone is enough
        pass
    return " ".join(words)


def _trace_log_path() -> Path:
    """Where the fallback trace goes: a per-user file in the system temp folder, never under the real home
    (the guard that warns about the real ~/.orch-tool must not write into it)."""
    if hasattr(os, "getuid"):
        who = str(os.getuid())
    else:
        import getpass

        who = re.sub(r"[^A-Za-z0-9._-]", "_", getpass.getuser())
    return Path(tempfile.gettempdir()) / f"orch-fallback-trace-{who}.log"


def _trace_fallback(real: Path, reason: str) -> None:
    """One line in the temp trace file (_trace_log_path) each time home() falls back to the real ~/.orch-tool,
    to find who uses it. Opt-in by the environment only: ORCH_TRACE_FALLBACKS (anything but empty or 0).
    Nothing under the real home is read or written for it (no marker file there); a temp folder inside the
    real home turns the trace off. Best effort, never raises; refuses a symlinked file (O_NOFOLLOW) or one
    owned by another user; mode 0600; emptied when over _TRACE_MAX."""
    try:
        if os.environ.get("ORCH_TRACE_FALLBACKS", "") in ("", "0"):
            return  # off unless asked for (a dev shell): a normal install never writes it
        log = _trace_log_path()
        if _is_under(log.parent.resolve(), real.parent.resolve()):
            return  # a temp folder inside the real home: write nothing (only the home itself is resolved)
        line = json.dumps(
            {
                "time": datetime.now(UTC).isoformat(timespec="seconds"),
                "pid": os.getpid(),
                "ppid": os.getppid(),
                "cmd": _trace_command(),
                "cwd": os.getcwd(),
                "reason": reason,
            }
        )
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
        flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        if not hasattr(os, "O_NOFOLLOW") and os.path.islink(log):
            return  # Windows has no O_NOFOLLOW: a symlinked trace file is refused up front
        fd = os.open(log, flags, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                return  # a FIFO or device there must not block or feed orch
            if hasattr(os, "getuid") and st.st_uid != os.getuid():
                return  # a shared temp folder: another user's file is not ours to write
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            if st.st_size > _TRACE_MAX:
                os.ftruncate(fd, 0)  # bounded: start over instead of keeping old generations
            os.write(fd, (line + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:  # noqa: BLE001 - a trace must never break orch
        pass


def home_candidates(include_real: bool = False) -> list[Path]:
    """Every place the user's orch folder can be, resolved, without the trust rules or any fallback trace:
    ORCH_HOME when set (as home() reads it), then ~/.orch-tool. For "is this path inside it" questions.
    With ORCH_HOME set and ORCH_HOME_STRICT, only ORCH_HOME (as orch_entry.home_candidates): the real folder
    is not a candidate. include_real=True keeps it anyway, for guards that must also avoid it."""
    env = os.environ.get("ORCH_HOME")
    real = (real_home() / ".orch-tool").resolve()
    strict = os.environ.get("ORCH_HOME_STRICT", "") not in ("", "0")
    if env and strict and not include_real:
        return [Path(env).resolve()]
    return [*([Path(env).resolve()] if env else []), real]


def home_override() -> Path | None:
    """$HOME when a process set it to somewhere other than the account's home (POSIX) and ORCH_HOME is unset,
    else None. orch never follows $HOME (a project .envrc can set it); init uses this to refuse instead of
    quietly writing the real orch folder (#905); home() refuses it for every command too (ORCH-4116)."""
    raw = os.environ.get("HOME")
    if os.name != "posix" or not raw or os.environ.get("ORCH_HOME"):
        return None
    try:
        a, b = Path(raw).resolve(), real_home().resolve()
    except (OSError, RuntimeError):
        return None
    return None if _same(a, b) else a


def home_override_text(other: Path) -> str:
    """Why orch refuses to run with HOME aimed elsewhere and ORCH_HOME unset (init, every use of home())."""
    return (
        f"HOME points to {other}, not to your account's folder, and orch keeps its own files in your "
        "account's folder. Nothing was written. "
        "Fix: set ORCH_HOME to a folder under your own home, or unset HOME."
    )


def home(root: Path | None = None) -> Path:
    """The user's orch folder: ORCH_HOME when set, else ~/.orch-tool. An ORCH_HOME that is not trusted (see
    _untrusted_rule) is refused, always: a folder that was asked for is used or refused, never replaced by
    the real one (ORCH-2410). ORCH_HOME_STRICT (anything but empty or 0, for tests and e2e) also refuses
    ORCH_HOME unset or empty, or aimed at the real folder. ORCH_HOME unset while HOME points somewhere else
    than the account's folder is refused too (a throwaway install must not use the real folder, ORCH-4116).
    The one fallback left (ORCH_HOME unset, HOME the account's or unset) leaves a
    line in the temp trace file when ORCH_TRACE_FALLBACKS is set (see _trace_fallback; nothing under the real
    home is used)."""
    real = real_home() / ".orch-tool"
    env = os.environ.get("ORCH_HOME")
    strict = os.environ.get("ORCH_HOME_STRICT", "") not in ("", "0")
    if not env:
        if strict:
            raise Refused(
                f"ORCH_HOME is not set, and ORCH_HOME_STRICT forbids using {real}. Nothing was written."
            )
        other = home_override()
        if other is not None:
            # ORCH-4116: a throwaway install (HOME=<temp>, own uv tool folder, no ORCH_HOME) used the real
            # orch folder, and its `addon add` restarted every real workspace's add-ons on its own build.
            # Before, only `orch init` refused this (#905).
            raise Refused(home_override_text(other))
        _trace_fallback(real, "unset")
        return real
    h = Path(env).resolve()
    if strict and _same(h, real.resolve()):
        raise Refused(
            f"ORCH_HOME ({env}) is the real {real}, and ORCH_HOME_STRICT forbids it. Nothing was written."
        )
    rule = _untrusted_rule(h, root)
    if rule is None:
        return h
    if strict:
        raise Refused(
            f"ORCH_HOME ({env}) is not a trusted folder (it must be under your home, outside the current "
            f"folder and any .git/.orch/.agents folder), and ORCH_HOME_STRICT forbids falling back to "
            f"{real}. Nothing was written."
        )
    # ORCH-2410: never the real folder in place of the one that was asked for. Before, a note went to stderr
    # and the command ran on (and wrote to) the real folder: a try-out with a throwaway ORCH_HOME in the temp
    # folder changed the person's own orch.
    raise Refused(
        f"ORCH_HOME ({env}) is not a trusted folder (it must be under your home, outside the current "
        f"folder and any .git/.orch/.agents folder), and orch does not use {real} in its place. Put "
        f"ORCH_HOME in a folder under your home, or unset it. Nothing was written."
    )


def copies_base(h: Path) -> Path:
    """Where the ticket copies of orch home `h` live: a SIBLING of the home, never inside it. Agents work in
    these copies, and the orch home is kept apart from the agents' working folders; a copy
    inside the home would mix the two.
    `~/.orch-tool` -> `~/.orch-work`; any other home -> `<parent>/.orch-work-<8 hex of its path>` (one per
    home; the name never holds the home's own name, which the agent's shell deny rules match as text)."""
    h = h.resolve()
    tag = hashlib.sha256(str(h).casefold().encode("utf-8")).hexdigest()
    names = [".orch-work"] if h.name == ".orch-tool" else []
    names += [f".orch-work-{tag[:8]}", f".oc-{tag[:16]}"]
    homes = [
        h,
        *(c for c in home_candidates(include_real=True) if c != h),
    ]  # the shell deny of ANY home applies
    for n in names:
        if not any(names_clash(c, h.parent / n) for c in homes):
            return h.parent / n
    return h.parent / names[-1]


def names_clash(h: Path, base: Path) -> bool:
    """`base` contains the name of home `h` (or <parent>/<name>) as text, when the name has 6+ characters: a
    copy folder named like that would be confused with the home. Folder names are kept as they are."""
    if len(h.name) < 6:
        return False
    b = str(base).replace("\\", "/").casefold()
    return h.name.casefold() in b or f"{h.parent.name}/{h.name}".casefold() in b


def copies_home(root: Path | None = None) -> Path:
    """copies_base(home(root))."""
    return copies_base(home(root))


def copies_candidates(include_real: bool = False) -> list[Path]:
    """copies_base of every home_candidates() entry: for "is this path inside an orch copy" questions."""
    return list(dict.fromkeys(copies_base(h) for h in home_candidates(include_real)))


def home_of_copies(base: Path) -> Path | None:
    """The orch home whose copies_base is `base` (resolved), or None."""
    try:
        b = base.resolve()
    except (OSError, RuntimeError):
        return None
    for h in home_candidates(include_real=True):
        if copies_base(h) == b:
            return h
    return None


def registry_path() -> Path:
    """The add-on list: home()/addons.json, always the same home as every other piece of state (running.json,
    run/, installed.json). Reading it from a trusted ORCH_HOME is safe because registry() drops what a crafted
    file could use: built-in entries need a shipped name, and a folder entry installs only from a snapshot at
    the exact guarded location whose hash is on that home's person-allowed list (written by the hand-off)."""
    return home() / "addons.json"


_ENTRY_KEYS = ("name", "source", "version", "approved", "hash", "folder", "git", "env", "previous", "own")


def _skip_note(name: object, why: str) -> None:
    label = re.sub(r"[^A-Za-z0-9._-]", "?", str(name))[:40]
    print(f"Note: the add-on list entry '{label}' was ignored: {why}.", file=sys.stderr)


def _builtin_ok(name: str) -> bool:
    """A built-in entry is real only when orch ships that add-on: its name is in SHIPPED_ADDONS (or, on a dev
    or test install with a local source, its folder is inside that source's workspace-addons, no link)."""
    if name in SHIPPED_ADDONS:
        return True
    from orch import home as orch_home

    if orch_home.install_kind() not in ("dev", "test") or not _is_local(repo()):
        return False
    base = Path(repo()) / "workspace-addons" / name
    return base.is_dir() and os.path.realpath(base) == os.path.abspath(base)


def registry(ships_check: bool = True) -> list[dict]:
    """Installed add-ons on this machine: [{name, source, version}]. source = "built-in" or a folder path.
    Entries a crafted file could use to steer an install are dropped with a note: a bad name, a built-in that
    orch does not ship, extra fields (only the known keys are kept)."""
    try:
        data = json.loads(registry_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    out = []
    for e in data:
        if not (isinstance(e, dict) and isinstance(e.get("name"), str) and isinstance(e.get("source"), str)):
            continue
        if not NAME_RE.match(e["name"]) or e["name"] in RESERVED:
            _skip_note(e["name"], "it is not a valid add-on name")
            continue
        if ships_check and e["source"] == "built-in" and not _builtin_ok(e["name"]):
            _skip_note(e["name"], "orch does not ship it")
            continue
        out.append({k: e[k] for k in _ENTRY_KEYS if k in e})
    return out


def tool_env_change_ok() -> None:
    """Anything that reinstalls orch's own tool environment (update, add-on add/remove) is a person's op on
    the account's own orch folder: on a NORMAL install with another ORCH_HOME it is refused, never run from
    that folder's add-on list."""
    from orch import home as orch_home

    if orch_home.install_kind() != "normal":
        return
    default = real_home() / ".orch-tool"
    if os.path.realpath(home()) != os.path.realpath(default):
        raise orch_home.HomeRefused(orch_home.MSG_ENV_CHANGE)


def _missing_source(e: dict) -> str | None:
    """Why this entry can not be installed any more (None = it can)."""
    if e["source"] == "built-in":
        local = _is_local(repo()) and not (Path(repo()) / "workspace-addons" / e["name"]).is_dir()
        return "it no longer ships with orch" if local else None
    if e.get("hash") is not None or e.get("approved") is True:  # a person's allowed snapshot: still the same?
        if not _entry_snapshot_ok(e):
            return f"it changed since you allowed it ({e['name']})"
        return None
    from orch import home as orch_home

    if orch_home.install_kind() not in (
        "dev",
        "test",
    ):  # never because a hand-off is running: it allows one hash
        return "it comes from a folder, and only you can allow that (in the dashboard)"
    return None if Path(e["source"]).is_dir() else f"its folder {e['source']} is gone"


_CATALOG_PATH = "workspace/src/orch/shipped_addons.json"
_source_catalog_cache: dict[tuple[str, str], frozenset[str] | None] = {}


def _catalog_names(text: str) -> frozenset[str] | None:
    """The add-on names in a shipped_addons.json text; None when it is not one (never an empty set: a
    broken file must not drop every built-in add-on)."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    names = frozenset(n for n in data if isinstance(n, str) and NAME_RE.match(n))
    return names or None


def _fetch_source_catalog(r: str, at: str) -> frozenset[str] | None:
    """The built-in add-ons the source orch installs from ships at `at` (its shipped_addons.json), or None
    when that can not be read (offline, another host). Tests replace this."""
    folder = file_repo(r)
    if folder is not None:
        from orch import safegit

        rc, out, _ = safegit.run(["show", f"{at}:{_CATALOG_PATH}"], folder, 10, read_only=True, root=folder)
        return _catalog_names(out) if rc == 0 else None
    m = re.fullmatch(r"https://github\.com/([^/]+)/([^/]+)", r.removesuffix(".git"))
    if not m:
        return None
    from urllib.request import urlopen

    url = f"https://raw.githubusercontent.com/{m[1]}/{m[2]}/{at}/{_CATALOG_PATH}"
    try:
        with urlopen(url, timeout=6) as resp:  # noqa: S310 (fixed https host)
            return _catalog_names(resp.read(512 * 1024).decode("utf-8", "replace"))
    except Exception:
        return None


def _source_catalog() -> frozenset[str] | None:
    """What the NEW orch ships, asked of the source once per command. The running orch's SHIPPED_ADDONS is the
    OLD catalog: after an add-on was removed from the repository (dashboard-tester, #1772) it still listed it,
    and uv failed on the folder the new source no longer has (ORCH-1369)."""
    at = (repo(), ref())
    if at not in _source_catalog_cache:
        _source_catalog_cache[at] = _fetch_source_catalog(*at)
    return _source_catalog_cache[at]


def _no_longer_ships(e: dict) -> bool:
    """A built-in add-on the orch being installed does not ship (an older install registered it, e.g.
    'scheduler', or 'dashboard-tester' after it left the repository). orch update drops it from the registry
    instead of failing on a folder the repository no longer has."""
    if e["source"] != "built-in":
        return False
    if _is_local(repo()):  # a placeholder folder (pyproject.toml only, no src/) is no add-on
        return not (Path(repo()) / "workspace-addons" / e["name"] / "src").is_dir()
    names = _source_catalog()
    return e["name"] not in (SHIPPED_ADDONS if names is None else names)


def _current_registry() -> list[dict]:
    """The registry without built-ins that no longer ship; saved back when one was dropped."""
    reg = registry(ships_check=False)  # a built-in orch no longer ships is dropped below, with its own note
    keep = [e for e in reg if not _no_longer_ships(e)]
    for e in reg:
        if e not in keep:
            print(f"Add-on {e['name']} removed: it no longer ships with orch.")
    if len(keep) < len(reg):
        _save_registry(keep)
    return keep


def _save_registry(entries: list[dict]) -> None:
    registry_path().parent.mkdir(parents=True, exist_ok=True)
    entries = sorted(entries, key=lambda e: e["name"])
    _write_atomic(registry_path(), json.dumps(entries, indent=2))


def installed_names() -> list[str]:
    return [e["name"] for e in registry()]


def _entry_spec(e: dict) -> str:
    if e["source"] == "built-in":
        return spec(f"workspace-addons/{e['name']}")
    return e["source"]


def _which_uv() -> str | None:
    """Find uv on PATH, allowing user installs even when running from home."""
    home = real_home()
    install_dirs = [home / ".local" / "bin", home / ".cargo" / "bin"]
    for name in ("UV_INSTALL_DIR", "XDG_BIN_HOME"):
        value = os.environ.get(name)
        if value and Path(value).is_absolute():
            install_dirs.append(Path(value))
    install_dirs = [p.resolve() for p in install_dirs]
    cwd = Path.cwd().resolve()
    # The home folder, or a folder above it, is no project: the person's own tools (winget, scoop, mise, nix,
    # ~/bin) all live below it, so the planted-uv check is for a project folder only (ORCH-5637).
    in_project = not home.resolve().is_relative_to(cwd)
    for entry in os.get_exec_path():
        folder = Path(entry)
        # Relative PATH entries must never choose a program from the project.
        if not folder.is_absolute():
            continue
        # An absolute command also avoids Windows' implicit current-directory lookup.
        found = shutil.which(str(folder / "uv"))
        if not found:
            continue
        resolved = Path(found).resolve()
        if in_project and resolved.is_relative_to(cwd) and resolved.parent not in install_dirs:
            continue
        return found
    return None


def run_uv(args: list[str]) -> None:
    """Tests replace this. Real: run uv and show its output."""
    uv = _which_uv()
    if not uv:
        raise Refused("uv is not installed. Run the orch install script first.")
    r = subprocess.run([uv, *args], text=True, capture_output=True)
    if r.returncode != 0:
        raise Refused(f"uv failed: {(r.stderr or r.stdout).strip()[-600:]}")


_REAL_RUN_UV = run_uv


def _same_python() -> list[str]:
    """A reinstall keeps the Python orch runs on, on every platform. Otherwise uv may pick a newer one and
    rebuild the env (lib/python3.11 -> 3.13): running services, still on the old paths, then failed every
    request. On Windows on ARM the installer chose an x64 Python (cryptography has no ARM64 Windows wheel);
    uv's own pick would try to compile it and fail. The interpreter itself when it is there, else its
    version."""
    base = getattr(sys, "_base_executable", None)
    if base and os.path.isfile(base):
        return ["--python", base]
    return ["--python", f"{sys.version_info.major}.{sys.version_info.minor}"]


def _reinstall_flags() -> list[str]:
    """Reinstall orch's own packages (named in this tool env's receipt) in place. A whole-env `--reinstall`
    removes the env's Scripts/bin folder: on Windows that fails while any orch runs ("Access is denied",
    "Executable already exists: orch.exe") and leaves the env without its packages. Per-package reinstall
    swaps the packages only (uv drops add-ons that are no longer asked for either way). No receipt: the whole
    env, as before."""
    names: list[str] = []
    try:
        data = tomllib.loads((Path(sys.prefix) / "uv-receipt.toml").read_text(encoding="utf-8"))
        for r in data["tool"]["requirements"]:
            n = r.get("name") if isinstance(r, dict) else None
            if isinstance(n, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", n) and n not in names:
                names.append(n)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    if "orch-workspace" not in names:
        return ["--reinstall"]
    return [a for n in names for a in ("--reinstall-package", n)]


def _tool_args(entries: list[dict]) -> list[str]:
    """uv arguments that install orch with these add-ons in one uv tool env. An entry that can not be
    installed any more is left out with a note (it stays in the registry), so one stale entry never blocks
    the rest."""
    # --refresh: a branch zip has the same URL after every push, so never take it from uv's cache.
    # --no-sources: an add-on's [tool.uv.sources] (sync's points orch-workspace at an editable checkout) must
    # never replace the core asked for here; an editable core has no install origin, so the next add-on add
    # fell back to main (ORCH-690).
    args = [
        "tool",
        "install",
        *_reinstall_flags(),
        "--refresh",
        "--no-sources",
        *_same_python(),
        spec("workspace"),
    ]
    used = []
    for e in entries:
        if e.get("env") is not None or e.get("own") is not None:
            continue  # from a link: its own environment (ORCH-4320); made here: orch's Python (ORCH-4321)
        why = _missing_source(e)
        if why:
            n = e["name"]
            print(
                f"Note: add-on {n} was left out: {why}. Remove it: orch addon uninstall {n}", file=sys.stderr
            )
            continue
        used.append(e)
        args += ["--with", _entry_spec(e)]
    from orch import addons_tested

    return [*args, *addons_tested._tested_flags(used)]


def _receipt_bins(env: Path) -> list[str]:
    """Where uv put this tool environment's commands (bin/orch ...), from its receipt; [] when unreadable."""
    try:
        data = tomllib.loads((env / "uv-receipt.toml").read_text(encoding="utf-8"))
        eps = data["tool"]["entrypoints"]
        return [str(e["install-path"]) for e in eps if isinstance(e.get("install-path"), str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _pin_env(env: Path) -> dict[str, str]:
    """UV_TOOL_DIR (the record's root's parent) and UV_TOOL_BIN_DIR (where the receipt says orch's commands
    are). A service runs with the account's HOME, which can differ from the HOME orch was installed with (a
    test home): without the bin pin uv looked at the account's ~/.local/bin, found another orch there
    ("Executable already exists") and failed after it had removed this one."""
    out = {"UV_TOOL_DIR": os.path.dirname(os.path.realpath(env))}
    bins = {os.path.dirname(b) for b in _receipt_bins(env)}
    if len(bins) == 1:
        out["UV_TOOL_BIN_DIR"] = bins.pop()
    return out


@contextlib.contextmanager
def _pinned_tool_dir(env: Path, active: bool):
    """uv reinstalls into the place the person installed to (the record's root's parent, and the bin folder of
    the receipt), never into where the caller's UV_TOOL_DIR, XDG_DATA_HOME or HOME would send it."""
    if not active:
        yield
        return
    pins = _pin_env(env)
    keep = {k: os.environ.get(k) for k in ("UV_TOOL_DIR", "UV_TOOL_BIN_DIR")}
    os.environ.pop("UV_TOOL_BIN_DIR", None)
    os.environ.update(pins)
    try:
        yield
    finally:
        for k, v in keep.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _reinstall_anywhere() -> bool:
    """Tests replace run_uv and run from the source tree: they may 'reinstall' without a tool folder."""
    return run_uv is not _REAL_RUN_UV


def _tool_env_writable() -> bool:
    """Whether this user may change orch's own environment (a reinstall replaces it)."""
    return os.access(os.path.realpath(sys.prefix), os.W_OK)


def _reinstall_plan() -> dict | None:
    """What a reinstall of orch's tool environment must carry over, or None when orch is not running from
    one. The installer's record (valid only for this very environment) decides the kind; none (an install from
    before the record existed) counts as `normal` and a normal record is written by this update, never an
    elevation. A source checkout without a record is no tool environment."""
    from orch import home as orch_home

    kind = orch_home.read_install_record() or (None if orch_home._source_tree() else "normal")
    if kind is None:
        return None
    env = Path(sys.prefix)
    return {"kind": kind, "env": env, "pin": os.path.dirname(os.path.realpath(env))}


def _record_text(plan: dict) -> str:
    from orch import home as orch_home

    return orch_home.install_record_text(plan["kind"], plan["env"])


def _tool_files() -> dict[str, tuple[str, frozenset[str]]] | None:
    """What is installed in orch's tool env: {distribution: (hash of its code files, add-on names it ships)}.
    The hash covers the RECORD lines of the package's own files (path and content hash), not its dist-info,
    so the same code installed again counts as unchanged. None when it cannot be read (then everything that
    runs restarts, as before)."""
    import importlib.metadata as md
    import sysconfig

    try:
        where = list(dict.fromkeys([sysconfig.get_path("purelib"), sysconfig.get_path("platlib")]))
        out: dict[str, tuple[str, frozenset[str]]] = {}
        for d in md.distributions(path=where):
            name = (d.metadata["Name"] or "").lower().replace("-", "_")
            record = d.read_text("RECORD")
            if not name or record is None:
                return None
            own = sorted(x for x in record.splitlines() if x.strip() and ".dist-info/" not in x.split(",")[0])
            digest = hashlib.sha256("\n".join([d.version or "", *own]).encode("utf-8")).hexdigest()
            if '"editable":true' in (d.read_text("direct_url.json") or "").replace(" ", ""):
                digest = secrets.token_hex(16)  # its code lives elsewhere: count it as changed every time
            names = frozenset(e.name for e in d.entry_points if e.group == "orch.addons")
            out[name] = (digest, names)
        return out
    except Exception:  # noqa: BLE001 - unknown: restart everything, the safe old way
        return None


def code_id(names) -> str | None:
    """One hash over the installed code of these distributions (their RECORD lines, as in _tool_files): it
    changes with every update that changed one of their files and stays the same when the same code is
    installed again. None when it cannot be told: not installed, a source checkout, or an install is being
    written right now."""
    import importlib.metadata as md
    import sysconfig

    try:
        where = list(dict.fromkeys([sysconfig.get_path("purelib"), sysconfig.get_path("platlib")]))
        # Python keeps a folder's package list for as long as the folder's change time stays the same; a file
        # system counts that time in coarse steps, so a package written right after a read was missed
        # (ORCH-4837)
        md.MetadataPathFinder.invalidate_caches()
        h = hashlib.sha256()
        for name in sorted(names):
            d = next(iter(md.distributions(name=name, path=where)), None)
            record = d.read_text("RECORD") if d else None
            if not record or '"editable":true' in (d.read_text("direct_url.json") or "").replace(" ", ""):
                return None
            own = sorted(x for x in record.splitlines() if x.strip() and ".dist-info/" not in x.split(",")[0])
            h.update("\n".join([name, *own, ""]).encode("utf-8"))
        return h.hexdigest()
    except Exception:  # noqa: BLE001 - unknown is an answer here
        return None


def _changed_addons(before, after) -> set[str] | None:
    """Add-ons whose running services use code the reinstall replaced (ORCH-2744: an add-on turned on in one
    workspace leaves the other workspaces' add-ons running). None = restart everything: orch itself or a
    shared library changed or went away, or a snapshot is missing. A package that is only new changes no
    running code (its services start through _start_added)."""
    if before is None or after is None:
        return None
    changed: set[str] = set()
    for dist, (digest, names) in before.items():
        if after.get(dist, (None,))[0] == digest:
            continue
        if not names:
            return None  # orch or a library every add-on imports
        changed |= names
    return changed


def _warm_uv_cache(args: list[str], plan: dict | None) -> None:
    """Fill uv's cache before the update marker is taken (ORCH-3398). With --refresh, uv fetches the
    repository zip once per package (its cache keys the URL with #subdirectory): orch and 14 add-ons took
    4 min, and every orch command answered "still updating" all that time. The same install into a throwaway
    tool folder does that download while orch still runs; the real install then only revalidates the cache.
    Best effort: when it fails the real install downloads, as before. Only for orch's own tool environment."""
    if plan is None or run_uv is not _REAL_RUN_UV:
        return
    uv = _which_uv()
    if not uv:
        return
    root = home()
    root.mkdir(parents=True, exist_ok=True)
    for old in root.glob("update-warm-*"):  # a copy a killed update left (an hour: never one still in use)
        with contextlib.suppress(OSError):
            if time.time() - old.stat().st_mtime > 3600:
                shutil.rmtree(old, ignore_errors=True)
    stage = Path(tempfile.mkdtemp(prefix="update-warm-", dir=root))  # its own: two updates may warm at once
    env = {**os.environ, "UV_TOOL_DIR": str(stage / "tools"), "UV_TOOL_BIN_DIR": str(stage / "bin")}
    try:
        subprocess.run([uv, *args], env=env, capture_output=True, text=True, timeout=1500)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _registry_bytes() -> bytes | None:
    """The add-on list file as it is on disk now (None: no file, or unreadable)."""
    try:
        return registry_path().read_bytes()
    except OSError:
        return None


def _install_tool(entries: list[dict], why: str = "") -> list[dict]:
    from orch import home as orch_home

    plan = _reinstall_plan()
    if plan is None and not _reinstall_anywhere():
        raise Refused("orch is not running from its tool folder, so it does not reinstall it.")
    from orch import winfinish

    if winfinish.updating(home()):  # another reinstall runs: refuse before the long download, not after it
        raise Refused("orch is still updating. Try again in a moment.")
    first = _tool_args(entries)
    listed = _registry_bytes()
    _warm_uv_cache(first, plan)  # the slow download, while orch still answers (ORCH-3398)
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(winfinish.replacing(home(), why))
        except winfinish.Busy:  # an expected refusal (another reinstall runs), not a crash
            raise Refused("orch is still updating. Try again in a moment.") from None
        if _registry_bytes() != listed:
            # the download ran without the marker, so another add-on command finished meanwhile; `first`
            # no longer holds what the list names and would take its package away again (ORCH-5526)
            raise Refused(
                "The add-on list changed while orch was downloading, so nothing was installed. "
                "Run the command again."
            )
        stack.enter_context(_pinned_tool_dir(Path(sys.prefix), plan is not None))
        kept = None
        if plan is not None:  # keep the old orch: uv removes it before it installs the new one
            try:
                kept = winfinish.backup_tool(plan["env"], _receipt_bins(plan["env"]))
            except OSError as e:
                raise Refused(
                    "Could not keep a copy of orch before the update, so nothing was changed. "
                    "Try again later."
                ) from e
        try:
            try:
                run_uv(first)
            except Exception as e:
                gone = _gone_in_uv_error(str(e), entries)
                if not gone:
                    raise
                rest = [x for x in entries if x["name"] not in gone]
                run_uv(_tool_args(rest))  # once more without them; a second failure is a real one
                _drop_gone(gone)
                entries = rest
        except Exception as e:
            restored = winfinish.restore_tool(kept) if kept else plan is None
            detail = str(e)
            if detail:
                print(detail, file=sys.stderr)  # uv's own words stay in the terminal / update log
            raise Refused(winfinish.plain_reason(detail, restored)) from e
        winfinish.discard_backup(kept)
    if plan and ((plan["env"] / "bin").exists() or (plan["env"] / "Scripts").exists()):
        orch_home.write_install_record(plan["env"], plan["kind"])
    return entries


def _gone_in_uv_error(detail: str, entries: list[dict]) -> set[str]:
    """Built-in add-ons uv could not find in the source ("has no subdirectory workspace-addons/<name>"): the
    source no longer ships them although the catalog check could not tell (offline catalog, ORCH-1369)."""
    named = set(re.findall(r"no subdirectory\W+workspace-addons[/\\]([A-Za-z0-9._-]+)", detail))
    return {e["name"] for e in entries if e["source"] == "built-in" and e["name"] in named}


def _drop_gone(gone: set[str]) -> None:
    """Take add-ons the source no longer ships off the registry (after the install without them worked), one
    plain line each."""
    for n in sorted(gone):
        print(f"Add-on {n} removed: it no longer ships with orch.")
    reg = registry(ships_check=False)
    if any(e["name"] in gone for e in reg):
        _save_registry([e for e in reg if e["name"] not in gone])


def _running_workspaces(root: Path) -> list[str]:
    """Registered workspaces with a live background service: on Windows they hold orch's tool folder."""
    from orch import services

    try:
        registered = _registered_workspaces(root)
        found = {
            e["workspace"]
            for e in services.running()
            if services.pid_alive(e.get("pid")) and Path(e["workspace"]).resolve() in registered
        }
    except Exception:
        return []
    return sorted(found)


def _dashboard_addresses(workspaces: list[str]) -> list[list]:
    """[host, port] where the dashboard of these workspaces answers now: its own port on this computer, and
    the address it listens on for other computers ([dashboard] listen, listen_port in .orch/config.toml)."""
    import ipaddress

    from orch import config, services

    found: list[list] = []
    try:
        runs = services.running()
    except Exception:
        return []
    for ws in workspaces:
        for e in runs:
            port = services._url_port(e.get("url")) if e.get("addon") == "dashboard" else None
            if e.get("workspace") == ws and port and ["127.0.0.1", port] not in found:
                found.append(["127.0.0.1", port])
        try:
            table = config.read(Path(ws)).get("dashboard")
            host = str(ipaddress.IPv4Address(str(table["listen"]).strip()))
            port = table["listen_port"]
            if host == "0.0.0.0" and table.get("listen_all") is not True:
                # an older default, now the private network address and 127.0.0.1 (ORCH-4310, ORCH-4391):
                # never all; 127.0.0.1 is where a gateway on this computer reaches it
                host = "127.0.0.1"
        except Exception:
            continue
        if isinstance(port, int) and not isinstance(port, bool) and 1024 <= port <= 65535:
            if [host, port] not in found:
                found.append([host, port])
    return found


def _called_by_a_service() -> bool:
    """This command was started by one of the running services (the dashboard answering a click): restarting
    it now would kill the request before its answer is sent."""
    from orch import services

    try:
        parent = os.getppid()
        return any(e.get("pid") == parent and services.pid_alive(parent) for e in services.running())
    except Exception:
        return False


def _start_added(root: Path, names) -> list[str]:
    """Start the background service of add-ons just added here (what "Start now" in the catalogue does), so a
    page that needs it works at once. Add-ons without a service are skipped by services.start."""
    if not names:
        return []
    from orch import services

    try:
        rows = services.start(root, only=set(names))
    except Exception as e:
        return [f"Could not start {', '.join(sorted(names))}: {services._printable(e)}"]
    lines = [f"Started: {r['addon']}" for r in rows if r.get("running")]
    lines += [f"{r['addon']} did not start: {r['error']}" for r in rows if r.get("error")]
    return lines


def _restart_later(root: Path, start=(), job: str | None = None, only: set[str] | None = None) -> None:
    """Restart the running services (and start the add-ons in `start`) from a detached helper once this
    command has ended (+1 s), so the service that started it answers first. If it can not start: now.
    `job`: the add-on job (addonjob) the helper marks finished once the services are back. `only`: restart
    just these add-ons' services (see _restart_updated)."""
    argv = [sys.executable, "-I", "-P", "-m", "orch.restartlater", str(root), str(os.getpid()), *start]
    if job:
        argv.append(f"--job={job}")
    if only is not None:
        argv.append("--only=" + ",".join(sorted(only)))
    kw: dict = {"start_new_session": True}
    if sys.platform == "win32":
        kw = {"creationflags": 0x00000008 | 0x00000200}  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(  # noqa: S603
            argv,
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            **kw,
        )
    except OSError:
        lines = _restart_updated(root, only=only) + _start_added(root, start)
        if job:
            from orch import addonjob

            addonjob.restarted(lines, job)


def _reinstall(
    entries: list[dict],
    *,
    save: bool,
    then: list[list[str]],
    root: Path,
    done: str,
    consents: list[str] = (),
    restart: bool = True,
    start: list[str] = (),
    swapped: bool = False,
) -> bool:
    """Reinstall orch with these add-ons, then (if `save`) store them as the registry and run the orch
    commands in `then` with the new code. Returns False when that happens later: on Windows orch can not
    replace its own files while it runs, so a finisher does it once this command has exited (winfinish.py).
    `consents`: add-ons whose consent (in `root`) this install recorded; the finisher drops them if it fails.
    `swapped`: orch itself was already replaced before this command (the install script), so all that runs is
    old code, whatever changes here.
    """
    from orch import addonjob, winfinish

    tool_env_change_ok()
    if not winfinish.needed():
        addonjob.progress("ready", "running")
        files_before = _tool_files() if restart and not swapped else None  # None: restart everything
        # without add-ons the source turned out not to ship any more
        entries = _install_tool(entries, f"{done}; workspace {root}")
        only = _changed_addons(files_before, _tool_files()) if restart else None
        addonjob.progress("ready", "done")
        path = registry_path()
        before = path.read_bytes() if save and path.exists() else None
        try:
            if save:
                _save_registry(entries)  # discovery in the project step needs the new entries
            for t in then:
                _turn_on(t)
        except Exception:
            addonjob.failing()
            if save:
                addonjob.rollback("running")
                if before is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(before)
                old = registry()
                if old != entries:  # the tool env too: no package of this failed install stays
                    try:
                        _install_tool(old, f"{done} failed, put back; workspace {root}")
                    except Exception as e:
                        addonjob.rollback("failed")
                        print(f"Note: could not put orch's add-ons back as they were: {e}", file=sys.stderr)
            raise
        if restart:  # what runs still uses the old files (an add-on add/remove replaced them): restart it
            if _called_by_a_service():
                jid = addonjob.restarting()  # the helper marks the add-on job finished once all is back
                _restart_later(root, start, job=jid, only=only)
                _say("The running services restart in a moment.")
            else:
                addonjob.progress("restart", "running")
                lines = _restart_updated(root, only=only) + _start_added(root, start)
                addonjob.restarted(lines)
                if lines:
                    _say("\n".join(lines))
        return True
    if winfinish.pending(home()):
        raise Refused(
            "An add-on install or update is still finishing in the background. "
            f"Try again in a minute. Log: {winfinish.log_path(home())}"
        )
    uv = _which_uv()
    if not uv:
        raise Refused("uv is not installed. Run the orch install script first.")
    reg = None
    if save:
        reg = (registry_path(), json.dumps(sorted(entries, key=lambda e: e["name"]), indent=2))
    try:
        plan = _reinstall_plan()
        if plan is None and not _reinstall_anywhere():
            raise Refused("orch is not running from its tool folder, so it does not reinstall it.")
        extra = (
            {
                "env": _pin_env(plan["env"]),
                "record": [str(plan["env"] / "orch-install.json"), _record_text(plan)],
                "bins": _receipt_bins(plan["env"]),
            }
            if plan
            else {}
        )
        running = _running_workspaces(root)
        if start and str(root.resolve()) not in running:
            # add-ons just added here: the finisher "starts the services again" in this workspace after
            # `then` turned them on, like POSIX does with _start_added (#705)
            running = sorted({*running, str(root.resolve())})
        if (
            running
        ):  # the finisher stops these first (they run from the folder it replaces), starts them after
            extra["services"] = running
            if page := _dashboard_addresses(running):
                extra["page"] = page  # the finisher shows "orch is updating" there while the dashboard is off
        if consents:
            extra["consents"] = [str(consent_path()), workspace_id(root), sorted(consents)]
        argv = [uv, *_tool_args(entries)]
        flog = winfinish.log_path(home())
        offset = flog.stat().st_size if addonjob.reporting() and flog.exists() else 0
        log = (
            winfinish.start(home(), argv, then, root, done, reg, extra)
            if extra
            else winfinish.start(home(), argv, then, root, done, reg)
        )
        addonjob.deferred(offset)  # the finisher's log after this offset says how it went
    except winfinish.Busy:
        raise Refused(
            "An add-on install or update is still finishing in the background. "
            f"Try again in a minute. Log: {winfinish.log_path(home())}"
        ) from None
    except RuntimeError as e:
        raise Refused(f"Could not finish the install: {e}. Reinstall orch with the install script.") from e
    print(
        f"Windows can not replace orch while it runs, so this finishes in the background once this command "
        f"has ended: {done}.\nThis takes a few minutes (the dashboard is off meanwhile); any orch command "
        f"says which step it is on. Then check with: orch addon list   Log: {log}\n"
        f"If the update fails, install the newest orch by hand in PowerShell: "
        f"irm https://raw.githubusercontent.com/severinlindenmann/orch/main/install.ps1 | iex"
    )
    return False


# ---------------------------------------------------------------- manifest


def _bad(why: str) -> Refused:
    return Refused(f"This add-on's {MANIFEST} is not valid: {why}.")


def _inside(base: Path, rel: str, what: str, must_be: str) -> Path:
    if not isinstance(rel, str) or not PATH_RE.match(rel):
        raise _bad(f"{what} must be a relative path inside the add-on folder")
    p = base / rel
    try:
        rp = p.resolve()
        rp.relative_to(base.resolve())
    except (ValueError, OSError):
        raise _bad(f"{what} leaves the add-on folder") from None
    if must_be == "dir" and not rp.is_dir():
        raise _bad(f"{what} is not a folder")
    if must_be == "file" and not rp.is_file():
        raise _bad(f"{what} is not a file")
    return rp


def _no_escaping_links(base: Path, folder: Path) -> None:
    """No link inside `folder` may point outside the add-on folder (the skill is copied into the project)."""
    b = base.resolve()
    for p in [folder, *folder.rglob("*")]:
        try:
            p.resolve().relative_to(b)
        except (ValueError, OSError):
            raise _bad(f"{p.name} is a link that leaves the add-on folder") from None


def _text_ok(v, limit: int) -> bool:
    return isinstance(v, str) and 0 < len(v) <= limit and "<" not in v and ">" not in v


def _remote_ref(node) -> bool:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("$ref", "$dynamicRef") and isinstance(v, str) and not v.startswith("#"):
                return True
            if _remote_ref(v):
                return True
    elif isinstance(node, list):
        return any(_remote_ref(v) for v in node)
    return False


def _ext_schema(base: Path, rel, key: str) -> dict:
    f = _inside(base, rel, key, "file")
    if f.stat().st_size > EXT_SCHEMA_MAX:
        raise _bad(f"{key} is larger than 32 KB")
    try:
        schema = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise _bad(f"{key} is not JSON") from None
    if not isinstance(schema, dict) or _remote_ref(schema):
        raise _bad(f"{key} must be a JSON Schema object without remote $ref")
    return schema


REF_KIND_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}(?::[a-z0-9][a-z0-9-]{0,31})?")
LINK_ICON_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
LINK_STATUS_RE = re.compile(r"[a-z0-9][a-z0-9 -]{0,23}")
LINK_MATCH_RE = re.compile(r"https?://[^\s<>\"'`]{1,300}")
FIELD_KEY_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _ticket_links_fields_acts(base: Path, m: dict) -> None:
    """[[ticket_links]] (reference types), [ticket_fields] (ticket fields) and [acts] (what
    `orch <name> act <verb>` offers; core knows only `refresh`)."""
    tl = m.setdefault("ticket_links", [])
    if not isinstance(tl, list) or len(tl) > 16:
        raise _bad("ticket_links has at most 16 reference types")
    kinds = set()
    for k in tl:
        match = k.get("match") if isinstance(k, dict) else None
        if isinstance(match, str):
            match = [match]
        ok = (
            isinstance(k, dict)
            and not set(k) - {"kind", "label", "icon", "match", "statuses", "preview"}
            and isinstance(k.get("kind"), str)
            and REF_KIND_RE.fullmatch(k["kind"])
            and k["kind"] not in ("url", "ticket", "artifact", "file")
            and k["kind"] not in kinds
            and _text_ok(k.get("label"), 24)
            and isinstance(k.get("icon"), str)
            and LINK_ICON_RE.fullmatch(k["icon"])
            and isinstance(match, list)
            and 0 < len(match) <= 8
            and all(isinstance(x, str) and LINK_MATCH_RE.fullmatch(x) for x in match)
            and isinstance(k.setdefault("statuses", []), list)
            and len(k["statuses"]) <= 12
            and all(isinstance(x, str) and LINK_STATUS_RE.fullmatch(x) for x in k["statuses"])
            and k.get("preview") in (None, "thumb")
        )
        if not ok:
            raise _bad("a [[ticket_links]] entry needs kind, label, icon and match (https:// pattern)")
        kinds.add(k["kind"])
        k["match"] = match
    tf = m.get("ticket_fields")
    if tf is not None:
        ok = (
            isinstance(tf, dict)
            and not set(tf) - {"section", "schema", "show_on_card"}
            and _text_ok(tf.get("section"), 24)
            and isinstance(tf.setdefault("show_on_card", []), list)
            and len(tf["show_on_card"]) <= 3
            and all(isinstance(x, str) and FIELD_KEY_RE.fullmatch(x) for x in tf["show_on_card"])
        )
        if not ok:
            raise _bad("[ticket_fields] has section, schema and show_on_card (at most 3 fields)")
        tf.setdefault("schema", m.get("ticket_ext"))
        if not isinstance(tf["schema"], str):
            raise _bad("[ticket_fields] needs a schema (or ticket_ext)")
        if "ticket_ext" in m and tf["schema"] != m["ticket_ext"]:
            raise _bad("[ticket_fields] schema and ticket_ext must be the same file")
        _ext_schema(base, tf["schema"], "ticket_fields schema")
    acts = m.setdefault("acts", {})
    if not isinstance(acts, dict) or len(acts) > 24:
        raise _bad("[acts] has at most 24 entries")
    for verb, a in acts.items():
        ok = (
            re.fullmatch(r"[a-z][a-z-]{0,20}", verb)
            and isinstance(a, dict)
            and not set(a) - {"summary", "who", "writes"}
            and _text_ok(a.get("summary"), 80)
            and a.setdefault("who", "anyone") in ("anyone", "people")
            and isinstance(a.setdefault("writes", []), list)
            and all(x == "refs" or x == f"ext.{m.get('name')}" for x in a["writes"])
        )
        if not ok:
            raise _bad(f"[acts.{verb}] has summary, who (anyone or people) and writes (refs, ext.<name>)")


def _check_permissions(m: dict) -> None:
    p = m.get("permissions")
    if p is None:
        return
    if not isinstance(p, dict) or set(p) - set(PERMISSION_KINDS):
        raise _bad("[permissions] has network, reads, programs and secrets")
    for k, v in p.items():
        if not isinstance(v, list) or len(v) > 20 or not all(_text_ok(x, 120) and x.strip() for x in v):
            raise _bad(f"permissions {k} is a list of at most 20 short plain words")


# [[home_card]] and [[ticket_panel]] (ORCH-4320, concept ORCH-3575 section 4): new places for an add-on,
# drawn by the dashboard from blocks only (stat, list, chart, chips), never the add-on's own HTML. `args` is
# the command after `orch <name>` that prints an orch.addon-view/1 answer; a ticket panel's args hold the
# slot "{ticket}" (the ticket id).
TICKET_SLOT = "{ticket}"
WHEN_RE = re.compile(r"[a-z0-9][a-z0-9 _-]{0,39}")


def _check_places(m: dict) -> None:
    cards = m.setdefault("home_card", [])
    if not isinstance(cards, list) or len(cards) > 3:
        raise _bad("home_card has at most 3 cards")
    for c in cards:
        if (
            not isinstance(c, dict)
            or set(c) - {"title", "args", "size", "refresh", "optional"}
            or not {"title", "args"} <= set(c)
        ):
            raise _bad("a [[home_card]] needs title and args (size, refresh and optional may be left out)")
        if not _text_ok(c["title"], 40) or not c["title"].strip():
            raise _bad("home_card title is at most 40 plain characters")
        if not _args_ok(c["args"]):
            raise _bad('home_card args is the command after orch <name>, e.g. ["card", "--json"]')
        c.setdefault("size", "small")
        if c["size"] not in ("small", "wide"):
            raise _bad("home_card size is small or wide")
        r = c.setdefault("refresh", 300)
        if isinstance(r, bool) or not isinstance(r, int) or not 30 <= r <= 86400:
            raise _bad("home_card refresh is 30 to 86400 seconds")
        if not isinstance(c.setdefault("optional", False), bool):
            raise _bad("home_card optional is true or false")
    panels = m.setdefault("ticket_panel", [])
    if not isinstance(panels, list) or len(panels) > 2:
        raise _bad("ticket_panel has at most 2 panels")
    for p in panels:
        if not isinstance(p, dict) or set(p) - {"title", "args", "when"} or not {"title", "args"} <= set(p):
            raise _bad("a [[ticket_panel]] needs title and args (when is optional)")
        if not _text_ok(p["title"], 40) or not p["title"].strip():
            raise _bad("ticket_panel title is at most 40 plain characters")
        a = p["args"]
        plain = [x for x in a if x != TICKET_SLOT] if isinstance(a, list) else None
        if plain is None or a.count(TICKET_SLOT) != 1 or len(a) > 6 or not _args_ok(plain):
            raise _bad(
                'ticket_panel args is the command after orch <name> with one "{ticket}", '
                'e.g. ["panel", "{ticket}"]'
            )
        w = p.setdefault("when", "ext")
        ok_when = w == "ext" or (
            isinstance(w, list)
            and 1 <= len(w) <= 8
            and all(isinstance(x, str) and WHEN_RE.fullmatch(x) for x in w)
        )
        if not ok_when:
            raise _bad('ticket_panel when is "ext" or a list of ticket kinds (bug, feature, other ...)')


def _check_about(m: dict) -> None:
    a = m.get("about")
    if a is None:
        return
    if not isinstance(a, dict) or set(a) - {"group", "can", "until", "turn_on"}:
        raise _bad("[about] has group, can, until and turn_on")
    if a.get("group") not in (None, *ABOUT_GROUPS):
        raise _bad("about group is " + ", ".join(ABOUT_GROUPS))
    for key in ("can", "until"):
        if key in a and not _text_ok(a[key], 90):
            raise _bad(f"about {key} is at most 90 plain characters")
    if a.get("turn_on") not in (None, "helpers", "person"):
        raise _bad("about turn_on is helpers or person")


def _check_machine_words(m: dict) -> None:
    """`commands` (ORCH-4479): at most 2 more top-level words the add-on brings (`orch server ...` runs
    `<run> server ...`), never a core word or its own name; only an add-on shipped with orch gets one
    (checked at routing). `outside_workspace`: its first words that also run where no workspace is."""
    words = m.get("commands", [])
    if not isinstance(words, list) or len(words) > 2 or not all(isinstance(w, str) and NAME_RE.match(w)
                                                                for w in words):  # fmt: skip
        raise _bad("commands lists at most 2 command words (lowercase letters, digits, dashes)")
    for w in words:
        if w in RESERVED or w == m["name"]:
            raise _bad(f"commands cannot take '{w}': it is a core command or the add-on's own name")
    outside = m.get("outside_workspace", [])
    if not isinstance(outside, list) or len(outside) > 8 or not all(isinstance(w, str) and NAME_RE.match(w)
                                                                   for w in outside):  # fmt: skip
        raise _bad("outside_workspace lists at most 8 of the add-on's first command words")
    bad = outside_word_bad(outside)
    if bad:
        raise _bad(f"outside_workspace cannot take '{bad}': it starts or acts in a workspace")


def outside_word_bad(words: list[str]) -> str | None:
    return next((w for w in words if w in ("start", "restart", "stop", "act")), None)


def _check_rule_area(m: dict) -> None:
    """[rule_area] (ORCH-4334): the add-on's place on the page of who changed what helpers may do.
    id, label, who (who can change it), page (a dashboard link, '#...'), page_label, and the optional
    commands after
    `orch <name>`: now (prints {"line": "<the rule now>"}) and past (prints its older changes as JSON
    rows)."""
    a = m.get("rule_area")
    if a is None:
        return
    keys = {"id", "label", "who", "page", "page_label", "now", "past"}
    if not isinstance(a, dict) or set(a) - keys or not {"id", "label"} <= set(a):
        raise _bad("[rule_area] has id, label, who, page, page_label, now and past (id and label needed)")
    if not isinstance(a["id"], str) or not re.fullmatch(r"[a-z][a-z0-9-]{1,31}", a["id"]):
        raise _bad("rule_area id is a short lowercase name")
    for key, n in (("label", 40), ("who", 90), ("page_label", 40)):
        if key in a and not _text_ok(a[key], n):
            raise _bad(f"rule_area {key} is at most {n} plain characters")
    if "page" in a and not (isinstance(a["page"], str) and re.fullmatch(r"#[a-z0-9/_-]{1,80}", a["page"])):
        raise _bad("rule_area page is a dashboard link such as #skills")
    for key in ("now", "past"):
        if key in a and not _args_ok(a[key]):
            raise _bad(f'rule_area {key} is the command after orch <name>, e.g. ["rules", "now"]')


def _check_replaces(m: dict) -> None:
    """[replaces.<old name>] (ORCH-4795): this add-on took over a part of one that left orch. commands = the
    old commands it answers for one release; title and text = the Home row of a workspace that had only the
    old one."""
    r = m.get("replaces")
    if r is None:
        return
    if not isinstance(r, dict) or not r or not all(NAME_RE.match(n) for n in r):
        raise _bad("[replaces.<name>] names an add-on that left orch")
    for spec in r.values():
        if not isinstance(spec, dict) or set(spec) - {"commands", "title", "text"}:
            raise _bad("[replaces.<name>] has commands, title and text")
        cmds = spec.setdefault("commands", [])
        if (
            not isinstance(cmds, list)
            or len(cmds) > 8
            or not all(isinstance(c, str) and re.fullmatch(r"[a-z][a-z-]{0,20}", c) for c in cmds)
        ):
            raise _bad("[replaces.<name>] commands is a short list of command words")
        for key, n in (("title", 60), ("text", 200)):
            if key in spec and not _text_ok(spec[key], n):
                raise _bad(f"[replaces.<name>] {key} is at most {n} plain characters")


def parse_manifest(file: Path, core: bool = False) -> dict:
    """Validate orch-addon.toml (addon-manifest.schema.json) and the paths it names. Never runs add-on code.
    Returns the manifest plus `dir` (its folder). Refused when anything is off."""
    try:
        m = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        raise _bad(f"it cannot be read ({type(e).__name__})") from None
    base = file.parent
    extra = set(m) - TOP_KEYS
    if extra:
        raise _bad(f"unknown key {sorted(extra)[0]}")
    if m.get("schema") != "orch.addon/1" or m.get("orch_api") != 1 or isinstance(m.get("orch_api"), bool):
        raise _bad('it needs schema = "orch.addon/1" and orch_api = 1')
    name = m.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise _bad("name is 2 to 32 lowercase letters, digits or dashes")
    if name in RESERVED and not (core and name in CORE_ADDONS):
        raise _bad(f"'{name}' is a core command and cannot be an add-on name")
    if not isinstance(m.get("version"), str) or not VERSION_RE.match(m["version"]):
        raise _bad("version is x.y.z")
    if not _text_ok(m.get("description"), 120):
        raise _bad("description is one plain sentence (at most 120 characters, no < or >)")
    if not isinstance(m.get("run"), str) or not MODULE_RE.match(m["run"]):
        raise _bad("run is a top-level module name")
    if "event_formats" in m:
        formats = m["event_formats"]
        if not isinstance(formats, list) or not all(
            isinstance(f, str) and re.fullmatch(r"[a-z0-9-]{1,40}/[0-9]{1,3}", f) for f in formats
        ):
            raise _bad("event_formats must list versioned adapter format IDs")
        _inside(base, "collector.py", "collector.py", "file")
    skill = _inside(base, m.get("skill"), "skill", "dir")
    if not (skill / "SKILL.md").is_file():
        raise _bad("the skill folder has no SKILL.md")
    _no_escaping_links(base, skill)
    block = m.get("agents_block", f"{m['skill']}/AGENTS-block.md")
    m["agents_block"] = block
    _inside(base, block, "agents_block", "file")
    if (
        "api-credits" in m
    ):  # only where it points: apicredits.py reads the file and reports a missing or wrong
        _inside(base, m["api-credits"], "api-credits", "any")  # one, so it hides no add-on
    if "ticket_ext" in m:
        _ext_schema(base, m["ticket_ext"], "ticket_ext")
    _ticket_links_fields_acts(base, m)
    bg = m.get("background", False)
    if not isinstance(bg, bool):
        raise _bad("background is true or false")
    m["background"] = bg
    d = m.get("dashboard")
    if d is not None:
        if not isinstance(d, dict) or set(d) - {
            "label",
            "icon",
            "order",
            "panel",
            "place",
            "stage",
            "title",
            "subtitle",
        }:
            raise _bad("[dashboard] has label, icon, order, panel, place, stage, title and subtitle")
        for key, size in (("title", 40), ("subtitle", 120)):
            if key in d and not _text_ok(d[key], size):
                raise _bad(f"dashboard {key} is at most {size} plain characters")
        if not _text_ok(d.get("label"), 24):
            raise _bad("dashboard label is at most 24 characters")
        # `panel`: an extra native card the dashboard knows how to draw (a fixed set)
        if d.get("panel") not in (None, "repeats", "links", "phone", "browser"):
            raise _bad("dashboard panel is repeats, links, phone or browser")
        if d.get("place") not in (None, "nav", "settings"):
            raise _bad("dashboard place is nav or settings")
        # `stage`: "preview" = not finished yet; the nav and Settings show a Preview tag beside the label
        if d.get("stage") not in (None, "preview"):
            raise _bad("dashboard stage is preview")
        if d.get("icon") not in ICONS:
            raise _bad("dashboard icon is not in the fixed icon set")
        order = d.get("order", 50)
        if isinstance(order, bool) or not isinstance(order, int) or not 0 <= order <= 99:
            raise _bad("dashboard order is 0 to 99")
        d["order"] = order
    _check_about(m)
    _check_rule_area(m)
    _check_replaces(m)
    _check_permissions(m)
    _check_places(m)
    _check_machine_words(m)
    if "min_orch" in m and not (isinstance(m["min_orch"], str) and MIN_ORCH_RE.fullmatch(m["min_orch"])):
        raise _bad('min_orch is a version such as "0.30"')
    _check_selfcheck(m)
    _check_selfcheck(m, "watch")
    _check_setup_check(m)
    _check_manager_task(m)
    if "merge_queue" in m:
        q = m["merge_queue"]
        if not isinstance(q, dict) or set(q) != {"read", "add"} or not all(map(_args_ok, q.values())):
            raise _bad("[merge_queue] needs read and add command arguments")
    _check_setup(m)
    _check_mcp_server(m)
    _check_run_card(m)
    _check_chat_notes(m)
    rc = m.get("read_commands")
    if rc is not None and not (
        isinstance(rc, list)
        and len(rc) <= 32
        and all(isinstance(r, str) and _args_ok(r.split()) and " ".join(r.split()) == r for r in rc)
    ):
        raise _bad(
            'read_commands lists at most 32 commands after orch <name>, such as "list" or "script list"'
        )
    tv = m.get("ticket_view", [])
    if not isinstance(tv, list) or len(tv) > 8:
        raise _bad("ticket_view has at most 8 rows")
    for row in tv:
        if (
            not isinstance(row, dict)
            or set(row) != {"field", "label", "format"}
            or not isinstance(row["field"], str)
            or not re.fullmatch(r"[a-z_][a-z0-9_]{0,31}", row["field"])
            or not _text_ok(row["label"], 24)
            or row["format"] not in FORMATS
        ):
            raise _bad("a [[ticket_view]] row needs field, label and format")
    m["ticket_view"] = tv
    for key in (
        "recommended",
        "runs_agents",
        "needs",
        "leave",
        "ticket_ext_inert",
        "checks_own_stop",
        "before_start",
        "starts_waiting",
        "reads_record",
        "ticket_text",
    ):
        if not isinstance(m.setdefault(key, False), bool):
            raise _bad(f"{key} is true or false")
    if "before_start_required" in m:
        key = m["before_start_required"]
        if not m["before_start"] or not isinstance(key, str) or not SWITCH_RE.fullmatch(key):
            raise _bad("before_start_required names one of its own settings and needs before_start = true")
    if "before_answer" in m:
        key = m["before_answer"]
        if not m["before_start"] or not isinstance(key, str) or not SWITCH_RE.fullmatch(key):
            raise _bad("before_answer names one of its own settings and needs before_start = true")
    gi = m.setdefault("gitignore", [])
    ok_gi = (
        isinstance(gi, list)
        and len(gi) <= 16
        and all(isinstance(x, str) and GITIGNORE_RE.fullmatch(x) for x in gi)
    )
    if not ok_gi:
        raise _bad("gitignore lines are relative paths inside the workspace (at most 16)")
    rq = m.setdefault("requires", [])
    if (
        not isinstance(rq, list)
        or len(rq) > 8
        or len(set(map(str, rq))) != len(rq)
        or not all(isinstance(x, str) and NAME_RE.match(x) for x in rq)
    ):
        raise _bad("requires is a list of add-on names")
    pg = m.get("page")
    if pg is not None:
        if (
            not isinstance(pg, dict)
            or set(pg) - {"path", "label", "live_session"}
            or not isinstance(pg.get("live_session", False), bool)
            or not isinstance(pg.get("path"), str)
            or not PAGE_PATH_RE.fullmatch(pg["path"])
            or ".." in pg["path"]
            or pg["path"].startswith("//")
            or ("label" in pg and not _text_ok(pg["label"], 24))
        ):
            raise _bad("[page] has a path that starts with / (and an optional label, live_session)")
        if not bg and pg.get("live_session") is not True:
            raise _bad("[page] needs background = true (or live_session = true: the dashboard draws it)")
    if any(r["format"] == "open-page" for r in tv) and pg is None:
        raise _bad("an open-page row needs a [page]")
    if "docs" in m:
        # its pages on the Documentation page (contracts/docs-pages.md); checked here, drawn by the dashboard
        from orch import docs

        try:
            m["docs_pages"] = docs.load(_inside(base, m["docs"], "docs", "file"), "docs")
        except docs.DocsError as e:
            raise _bad(f"its docs file is not valid ({e})") from None
    m["dir"] = base
    return m


def _entry_points() -> list[tuple[str, str]] | dict[str, str]:
    """name -> module from the entry-point group orch.addons (tests replace this)."""
    from importlib.metadata import entry_points

    return [(ep.name, ep.value) for ep in entry_points(group="orch.addons")]


def _manifest_file(module: str) -> Path | None:
    if not MODULE_RE.match(module):
        return None
    try:
        s = importlib.util.find_spec(module)  # top-level only: nothing is imported
    except (ImportError, ValueError):
        return None
    if not s or not s.submodule_search_locations:
        return None
    for loc in s.submodule_search_locations:
        f = Path(loc) / MANIFEST
        if f.is_file():
            return f
    return None


def core_manifests() -> dict[str, dict]:
    base = Path(__file__).resolve().parent / "builtin"
    return {n: _installed_manifest(base / n / MANIFEST, core=True) for n in CORE_ADDONS}


def bundled_manifests() -> dict[str, dict]:
    """The manifests of the shipped add-ons as they were when this orch was built (shipped_addons.json, from
    scripts/gen_shipped_addons.py). Read from the package: no source folder and no network needed."""
    try:
        data = json.loads(
            (Path(__file__).resolve().parent / "shipped_addons.json").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}
    return (
        {n: m for n, m in data.items() if n in SHIPPED_ADDONS and isinstance(m, dict)}
        if isinstance(data, dict)
        else {}
    )


def shipped_available(fetch: bool = True) -> dict[str, dict]:
    """Manifests of the shipped add-ons that are not installed yet.
    From the local source folder when there is one; else with fetch=True the manifest is previewed from the
    repo (one small download each), and with fetch=False it comes from the bundle inside the package (never
    the network). An add-on whose manifest cannot be read is left out."""
    have = set(discover())
    bundle = {} if _is_local(repo()) or fetch else bundled_manifests()
    local = _is_local(repo())
    out = {}
    for name in SHIPPED_ADDONS:
        if name in have:
            continue
        try:
            if local:
                out[name] = folder_manifest(Path(repo()) / "workspace-addons" / name)
            elif fetch:
                out[name] = preview_builtin(name)
            elif name in bundle:
                out[name] = bundle[name]
        except Refused:
            continue
    return out


def shipped_recommended(fetch: bool = True) -> dict[str, dict]:
    """Manifests of the shipped add-ons that are not installed yet and say recommended = true."""
    return {n: m for n, m in shipped_available(fetch).items() if m.get("recommended")}


_MANIFESTS: dict[tuple[str, bool], tuple] = {}  # (manifest file, core) -> (read at, marks, the manifest)
MANIFEST_FOR = 60.0


def _manifest_marks(file: Path, skill: str) -> list:
    """The time, size and inode of what an install or an update of a package replaces."""
    out = []
    for p in (file, file.parent, file.parent / skill, file.parent / skill / "SKILL.md"):
        st = p.stat()
        out.append((st.st_mtime_ns, st.st_size, st.st_ino))
    return out


def _installed_manifest(file: Path, core: bool = False) -> dict:
    """parse_manifest of an installed package, kept for MANIFEST_FOR seconds while its files stay the same.
    A dashboard state build asked for all of them eight times, with every path of every skill folder resolved:
    a tenth of what the dashboard used (ORCH-5741)."""
    key, now = (str(file), core), time.monotonic()
    had = _MANIFESTS.get(key)
    if had and now - had[0] < MANIFEST_FOR:
        with contextlib.suppress(OSError):
            if _manifest_marks(file, had[2]["skill"]) == had[1]:
                return copy.deepcopy(had[2])
    m = parse_manifest(file, core=core)
    with contextlib.suppress(OSError):
        _MANIFESTS[key] = (now, _manifest_marks(file, m["skill"]), copy.deepcopy(m))
    return m


def _preinstalled(entry: dict) -> dict | None:
    """The manifest of a built-in add-on whose package is already in orch's own environment (one entry point,
    a manifest that agrees, the same version when one was asked for), else None."""
    eps = _entry_points()
    eps = list(eps.items()) if isinstance(eps, dict) else list(eps)
    mods = [m for n, m in eps if n == entry["name"]]
    if len(mods) != 1 or (f := _manifest_file(mods[0])) is None:
        return None
    try:
        m = parse_manifest(f)
    except Refused:
        return None
    if m["name"] != entry["name"] or m["run"] != mods[0]:
        return None
    return m if entry["version"] in (UNKNOWN_VERSION, m["version"]) else None


_CACHE_RESET = threading.Lock()


def discover() -> dict[str, dict]:
    """Every installed add-on with a valid manifest, by name (the built-in core ones included)."""
    with _CACHE_RESET:  # two threads in it at once: a KeyError inside Python now and then (ORCH-5775)
        importlib.invalidate_caches()
    eps = _entry_points()
    eps = list(eps.items()) if isinstance(eps, dict) else list(eps)
    names = [n for n, _ in eps]
    installed = set(installed_names())
    out = {}
    for name, module in eps:
        # one name, one package: a second entry point with the same name disables both;
        # and only add-ons the user installed through orch (registry) count
        if names.count(name) > 1 or name not in installed:
            continue
        f = _manifest_file(module)
        if f is None:
            continue
        try:
            m = _installed_manifest(f)
        except Refused:
            continue
        if m["name"] != name or m["run"] != module:  # the entry point must say what the manifest says
            continue
        out[name] = m
    for e in registry(ships_check=False):  # add-ons from a link: their own environment (ORCH-4320)
        if e.get("env") is not None and e["name"] not in out and names.count(e["name"]) == 0:
            from orch import addongit

            gm = addongit.manifest_of(e)
            if gm is not None:
                out[e["name"]] = gm
        elif e.get("own") is not None and e["name"] not in out and names.count(e["name"]) == 0:
            from orch import addonown  # made in a workspace: its copy, run by orch's Python (ORCH-4321)

            om = addonown.manifest_of(e)
            if om is not None:
                out[e["name"]] = om
    return {**out, **core_manifests()}


def command(m: dict, *args: str) -> list[str]:
    """How an add-on's command starts: `python -P -m <run> <args>`; an add-on made in a workspace runs its one
    file, the copy the person said yes to, isolated (`-I`: no folder, no user packages; ORCH-4321)."""
    if m.get("script"):
        return [sys.executable, "-I", m["script"], *args]
    return [python_of(m), "-P", "-m", m["run"], *args]


def load_check(m: dict) -> list[str]:
    """The command that only loads an add-on's code, the same way `command` starts it (for orch doctor): the
    package is imported; the one file of an add-on made in a workspace is read and run up to its commands
    (it has no package to import; ORCH-5455)."""
    if m.get("script"):
        code = "import runpy, sys; runpy.run_path(sys.argv[1], run_name='orch_load_check')"
        return [sys.executable, "-I", "-c", code, m["script"]]
    return [python_of(m), "-P", "-c", f"import {m['run']}"]


def python_of(m: dict | None) -> str:
    """The Python an add-on runs with: its own environment's (an add-on from a link), else orch's."""
    return (m or {}).get("python") or sys.executable


def addon_env(m: dict | None, env: dict[str, str]) -> dict[str, str]:
    """The environment an add-on's process gets: an add-on from a link only the cleaned one (no keys, tokens
    or dashboard login), every other one `env` as it is."""
    if (m or {}).get("outside") or (m or {}).get("own"):
        from orch import addongit

        return addongit.clean_env(env)
    return env


def folder_manifest(folder: Path) -> dict:
    """The manifest of a source folder that is not installed yet (preview before consent)."""
    found = [p for pat in (f"src/*/{MANIFEST}", f"*/{MANIFEST}") for p in sorted(folder.glob(pat))]
    if not found:
        raise Refused(f"{folder} has no {MANIFEST} inside its Python package.")
    return parse_manifest(found[0])


# ---------------------------------------------------------------- activation (.orch/addons.json)


def activation_path(root: Path) -> Path:
    return root / ".orch" / "addons.json"


def consent_path() -> Path:
    return home() / "consent.json"


DAMAGED = ".damaged"  # consent.json.damaged, consent.json.damaged-2 ...: copies kept before a repair


def _read_consents() -> tuple[list[dict], str | None, bytes | None]:
    """(entries, what is wrong with the file or None, the bytes of a damaged file or None). A damaged file
    (cut off by a crash, a full disk or a sync) still gives every entry that is whole: one bad end
    does not turn every add-on off in every workspace (ORCH-5696). Wrong and no bytes: it did not open."""
    try:
        raw = consent_path().read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return [], None, None
    except OSError as e:
        return [], e.strerror or type(e).__name__, None
    text = raw.decode("utf-8", "replace")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        data = None
    if isinstance(data, list):
        return [e for e in data if isinstance(e, dict)], None, None
    whole, at, read = [], text.find("{"), json.JSONDecoder()
    while at >= 0:
        end = at + 1
        try:
            e, end = read.raw_decode(text, at)
        except (ValueError, RecursionError):
            e = None
        if isinstance(e, dict) and all(
            isinstance(e.get(k), str) for k in ("workspace_id", "workspace", "name")
        ):
            whole.append(e)
        at = text.find("{", end)
    return whole, "it is damaged", raw


def _consents() -> list[dict]:
    return _read_consents()[0]


def _damaged_copies() -> list[Path]:
    p = consent_path()
    try:
        return sorted(p.parent.glob(f"{p.name}{DAMAGED}*"))
    except OSError:
        return []


def _went_off(root: Path, copies: list[Path] | None) -> list[str]:
    """The add-ons this workspace lists that have no entry on this computer. `copies`: only when the workspace
    is older than the last damage; one set up later (a fresh clone) lost nothing by it."""
    try:
        if read_local_id(root) is None:
            return []
        if copies is not None:
            made = (root / ".orch" / ".local-id").stat().st_mtime
            if not copies or made > max(c.stat().st_mtime for c in copies):
                return []
    except OSError:
        return []
    return sorted(n for n in listed(root) if not _stale_consent(root, n))


def _record_words() -> str:
    from orch import macfolders

    return f"The record of the add-ons turned on on this computer ({macfolders.shown(consent_path())})"


def _closed(why: str) -> dict:
    return {
        "kind": "closed",
        "text": f"{_record_words()} cannot be opened: {why}. So every add-on shows as off.",
        "fix": "Close the program that holds the file or make it readable for you, then try again.",
        "off": [],
    }


def consent_problem(root: Path | None = None) -> dict | None:
    """{"kind", "text", "fix", "off"} when the record of the add-ons turned on on this computer cannot be read
    or is damaged, or was damaged and add-ons of this workspace are off since then; else None (ORCH-5696)."""
    from orch import macfolders

    _, why, raw = _read_consents()
    what = _record_words()
    if why and raw is None:
        return _closed(why)
    copies = _damaged_copies()
    if not why and not copies:
        return None
    off = _went_off(root, None if why else copies) if root is not None else []
    if not why and not off:
        return None
    text = f"{what} {'is' if why else 'was'} damaged."
    if off:
        text += f" Off here because of it: {', '.join(off)}."
    if not why:
        text += f" The damaged file is kept: {macfolders.shown(copies[-1])}."
    if off:
        fix = f"Turn on again: orch addon add {' '.join(off)}"
    else:
        on = sorted(active(root)) if root is not None else []
        fix = (
            "To repair it, turn one add-on on again in a workspace: "
            f"orch addon add {on[0] if on else '<name>'} (the damaged file is kept)"
        )
    return {"kind": "damaged" if why else "repaired", "text": text, "fix": fix, "off": off}


def _consents_to_change() -> list[dict]:
    """The entries, for a caller that saves them changed. Refused while the record cannot be opened: what is
    saved then would lose every entry in it."""
    entries, why, raw = _read_consents()
    if why and raw is None:
        bad = _closed(why)
        raise Refused(f"{bad['text']} Nothing was changed. {bad['fix']}")
    return entries


def _keep_damaged() -> None:
    """A copy of a damaged record beside it, before the repaired one takes its place (never over a copy)."""
    raw = _read_consents()[2]
    if raw is None:
        return
    copies = _damaged_copies()
    if any(c.read_bytes() == raw for c in copies):
        return
    p, n = consent_path(), 1
    while True:
        f = p.with_name(f"{p.name}{DAMAGED}{'' if n == 1 else f'-{n}'}")
        try:
            with open(f, "xb") as out:
                try:
                    out.write(raw)
                    out.flush()
                except OSError:
                    out.close()
                    f.unlink(missing_ok=True)  # half a copy is none; the damaged file itself stays
                    raise
            return
        except FileExistsError:
            n += 1


def _write_consents(items: list[dict]) -> None:
    consent_path().parent.mkdir(parents=True, exist_ok=True)
    _keep_damaged()
    _write_atomic(consent_path(), json.dumps(items, indent=2))


ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _orch_dir_is_plain(root: Path) -> bool:
    """.orch/ is a real folder (no symlink or junction): an agent could point it elsewhere."""
    from orch import winacl

    try:
        st = (root / ".orch").lstat()
    except OSError:
        return True  # not there yet: a write makes it
    if not stat.S_ISDIR(st.st_mode):
        return False
    try:
        winacl.no_reparse(root / ".orch")
    except Refused:
        return False
    return True


_SUP = os.supports_dir_fd
# The platform can do every step relative to an open folder (POSIX); Windows keeps the path code.
_DIRFD = hasattr(os, "O_DIRECTORY") and os.open in _SUP and os.link in _SUP and os.rename in _SUP


def _dirfd_ok() -> bool:
    return _DIRFD


def _open_orch(root: Path, create: bool) -> int | None:
    """.orch/ opened ONCE as a folder fd (O_DIRECTORY|O_NOFOLLOW): a link is never followed, so a swap of the
    folder after this point cannot move a read or write elsewhere. None when it is missing, a link or not
    ours (create=True makes it first)."""
    p = root / ".orch"
    if create:
        with contextlib.suppress(FileExistsError):
            os.mkdir(p, 0o777)
    try:
        fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None
    if not stat.S_ISDIR(st.st_mode) or (hasattr(os, "getuid") and st.st_uid != os.getuid()):
        os.close(fd)
        return None
    return fd


def _parse_id(raw: bytes) -> str | None:
    v = raw.decode("utf-8", "replace").strip()
    return v if ID_RE.match(v) else None


def read_local_id(root: Path) -> str | None:
    """The valid id in .orch/.local-id, or None. A link, a special file or a link as .orch/ is damaged: it is
    never followed (O_NOFOLLOW relative to the .orch folder fd; Windows: lstat and reparse checks)."""
    if _dirfd_ok():
        dfd = _open_orch(root, False)
        if dfd is None:
            return None
        try:
            fd = os.open(".local-id", os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0), dir_fd=dfd)
        except OSError:
            return None
        finally:
            os.close(dfd)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                return None
            return _parse_id(os.read(fd, 256))
        except OSError:
            return None
        finally:
            os.close(fd)
    if not _orch_dir_is_plain(root):
        return None
    f = root / ".orch" / ".local-id"
    try:
        st = f.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return None
        fd = os.open(f, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        return _parse_id(os.read(fd, 256))
    except OSError:
        return None
    finally:
        os.close(fd)


_LOCAL_ID_BLOCKED = "orch could not write this workspace's id: something is in the way at .orch/.local-id."
_LINK_REFUSED = "The .orch folder of this workspace is a link. orch does not follow it; ask the owner."


def _wait_for_winner(root: Path) -> str | None:
    """A writer that just linked its file holds it with 2 links for a moment (read_local_id says None):
    look again for about 50 ms before treating the file as damaged."""
    for _ in range(10):
        cur = read_local_id(root)
        if cur is not None:
            return cur
        time.sleep(0.005)
    return read_local_id(root)


def put_local_id(root: Path, v: str, *, replace: bool = False) -> str:
    """Write id `v` to .orch/.local-id through a temp file in .orch/: a link is replaced, never written
    through. Without `replace` the first writer wins (a valid id already there is returned and kept); a
    damaged or link file is replaced. A link as .orch/ is refused. Returns the id that is in the file.
    POSIX: every step is relative to ONE open .orch folder fd, and the folder is checked against its path
    afterwards (a swap is refused). Windows (no dir_fd): path code with winacl.no_reparse before and after."""
    tmpname = f".local-id.{secrets.token_hex(4)}.tmp"
    if not _dirfd_ok():
        return _put_by_path(root, v, replace, tmpname)
    dfd = _open_orch(root, True)
    if dfd is None:
        raise Refused(_LINK_REFUSED)
    try:
        st0 = os.fstat(dfd)
        try:
            fd = os.open(tmpname, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(v + "\n")
            out = v
            done = False
            if not replace:
                try:
                    os.link(tmpname, ".local-id", src_dir_fd=dfd, dst_dir_fd=dfd, follow_symlinks=False)
                    done = True
                except FileExistsError:
                    cur = _wait_for_winner(root)
                    if cur is not None:
                        out, done = cur, True
                except (OSError, NotImplementedError):
                    # no hard links here (EPERM): a valid id already there still wins (#585)
                    cur = read_local_id(root)
                    if cur is not None:
                        out, done = cur, True
            if not done:
                try:
                    os.rename(tmpname, ".local-id", src_dir_fd=dfd, dst_dir_fd=dfd)  # POSIX rename replaces
                except OSError:  # e.g. a folder planted at .local-id
                    raise Refused(_LOCAL_ID_BLOCKED) from None
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmpname, dir_fd=dfd)
        try:
            now = os.stat(root / ".orch", follow_symlinks=False)
        except OSError:
            raise Refused(_LINK_REFUSED) from None
        if (now.st_dev, now.st_ino) != (st0.st_dev, st0.st_ino):
            raise Refused(_LINK_REFUSED)
        return out
    finally:
        os.close(dfd)


def _put_by_path(root: Path, v: str, replace: bool, tmpname: str) -> str:
    from orch import winacl

    if not _orch_dir_is_plain(root):
        raise Refused(_LINK_REFUSED)
    d = root / ".orch"
    d.mkdir(parents=True, exist_ok=True)
    f = d / ".local-id"
    tmp = d / tmpname
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(v + "\n")
        out, done = v, False
        if not replace:
            try:
                os.link(tmp, f)
                done = True
            except FileExistsError:
                cur = _wait_for_winner(root)
                if cur is not None:
                    out, done = cur, True
            except OSError:
                # no hard links here (EPERM): a valid id already there still wins (#585)
                cur = read_local_id(root)
                if cur is not None:
                    out, done = cur, True
        if not done:
            try:
                os.replace(tmp, f)
            except OSError:  # e.g. a folder planted at .local-id
                raise Refused(_LOCAL_ID_BLOCKED) from None
        try:
            winacl.no_reparse(d)
        except Refused:
            raise Refused(_LINK_REFUSED) from None
        return out
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def workspace_id(root: Path, create: bool = False) -> str | None:
    """Random id in gitignored .orch/.local-id. Consent is bound to it: a clone or copy has none."""
    v = read_local_id(root)
    if v is not None or not create:
        return v
    return put_local_id(root, secrets.token_hex(16))


def folder_hash(folder: Path) -> str:
    """Content hash of a local add-on folder (paths + bytes; no .git, caches, virtual envs, build output)."""
    h = hashlib.sha256()
    skip = {".git", "__pycache__", ".venv", "node_modules", ".pytest_cache", ".ruff_cache", "build", "dist"}
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder)
        top = rel.parts[0]  # build/cache names are skipped only at the top level, never nested
        if top in skip or top.endswith(".egg-info") or "__pycache__" in rel.parts or not p.is_file():
            continue
        h.update(rel.as_posix().encode() + b"\0")
        try:
            h.update(p.read_bytes())
        except OSError:
            h.update(b"?")
    return h.hexdigest()


def _record_for(root: Path, name: str, wid: str, reg: list[dict] | None = None) -> dict:
    src = next((e["source"] for e in (registry() if reg is None else reg) if e["name"] == name), "built-in")
    rec = {
        "workspace_id": wid,
        "workspace": str(root.resolve()),
        "name": name,
        "source": "built-in" if src == "built-in" else "local",
    }
    if src != "built-in":
        rec["path"] = str(Path(src).resolve())
        rec["hash"] = folder_hash(Path(src))
    return rec


def _said_here(e: dict, root: Path, wid: str | None, name: str) -> bool:
    """A yes to `name` in this workspace. A duplicated folder has the same workspace id as the first one: each
    has its own yes, so the duplicate never turns an add-on on or off there."""
    if e.get("workspace_id") != wid or e.get("name") != name:
        return False
    other = e.get("workspace")
    try:  # by identity: on macOS and Windows one folder has several spellings
        if not isinstance(other, str) or os.path.samefile(other, root):
            return True
        return read_local_id(Path(other)) != wid
    except (OSError, ValueError):
        return True  # gone or not readable: never a yes that outlives a no


def record_consent(root: Path, name: str, reg: list[dict] | None = None) -> None:
    """The user turned `name` on in this workspace, on THIS machine (not from a file that arrived by git).
    reg: the add-on list as it will be once a pending install is done (default: as it is now)."""
    from orch import config

    config.switches_here(root)  # ORCH-5821: its changeover reads the earlier yeses, never this one
    wid = workspace_id(root, create=True)
    rec = _record_for(root, name, wid, reg)
    # replace this workspace's record; prune records of workspaces that no longer exist
    keep = [
        e
        for e in _consents_to_change()
        if isinstance(e.get("workspace"), str)
        and Path(e["workspace"]).is_dir()
        and not _said_here(e, root, wid, name)
    ]
    _write_consents([*keep, rec])


def drop_consent(root: Path, name: str) -> None:
    wid = workspace_id(root)
    _write_consents([e for e in _consents_to_change() if not _said_here(e, root, wid, name)])


def _stale_consent(root: Path, name: str) -> bool:
    """A consent record exists for this workspace and add-on but no longer matches (local folder changed)."""
    wid = workspace_id(root)
    return wid is not None and any(
        e.get("workspace_id") == wid and e.get("name") == name for e in _consents()
    )


def consented(root: Path, name: str) -> bool:
    wid = workspace_id(root)
    if wid is None:
        return False
    for rec in _consents():
        if rec.get("workspace_id") != wid or rec.get("name") != name:
            continue
        try:
            if rec == _record_for(root, rec["name"], wid):
                return _own_unchanged(root, name)
        except OSError:
            return False
    return False


def _own_unchanged(root: Path, name: str) -> bool:
    """An add-on made in a workspace counts only while its folder there is exactly what the person said yes to
    (a teammate's or a helper's change turns it off here until a new yes; ORCH-4321)."""
    e = next((x for x in registry(ships_check=False) if x["name"] == name), None)
    if e is None or e.get("own") is None:
        return True
    from orch import addonown

    return addonown.live_ok(root, e)


def listed(root: Path) -> dict[str, dict]:
    """What .orch/addons.json says (it may have come with a git clone: a wish, not a switch)."""
    try:
        data = json.loads(activation_path(root).read_text(encoding="utf-8"))
        a = data["active"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(a, dict):
        return {}
    return {k: v for k, v in a.items() if isinstance(k, str) and NAME_RE.match(k) and isinstance(v, dict)}


LIST_FILE = ".orch/addons.json"


def list_problem(root: Path) -> dict | None:
    """{"file", "text", "fix"} when .orch/addons.json is there but cannot be read (cut in half by a sync, a
    git conflict, held by another program), else None. listed() answers {} for such a file, which reads as
    "every add-on is off": whoever would then write the list, stop a process or end its own loop asks here
    first (ORCH-5552)."""
    try:
        data = json.loads(activation_path(root).read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as e:
        why = e.strerror or type(e).__name__
    except ValueError:  # not JSON, or not UTF-8
        why = "it is cut off or not complete"
    else:
        if isinstance(data, dict) and isinstance(data.get("active", {}), dict):
            return None
        why = "it does not hold a list of add-ons"
    return {
        "file": LIST_FILE,
        "text": f"The add-on list {LIST_FILE} cannot be read: {why}.",
        "fix": (
            "Bring back a good copy of it (from git or a backup), or delete it and turn your add-ons on "
            "again: orch addon add <name>"
        ),
    }


def list_readable(root: Path, done: str = "Nothing was changed.") -> None:
    """Refuse, with the file and the way back, when the add-on list cannot be read: before a command that
    would save the list (and lose the entries it could not read) or act on "nothing is on"."""
    bad = list_problem(root)
    if bad:
        raise Refused(f"{bad['text']} {done} {bad['fix']}")


def still_on(root: Path, name: str) -> bool:
    """For an add-on's background process: is it still turned on here? Also yes while the add-on list
    cannot be read, so a damaged file ends no running process."""
    return name in active(root) or list_problem(root) is not None


def _check_mcp_server(m: dict) -> None:
    """[mcp_server] (ORCH-4535): one program server of the add-on's own that every helper run gets."""
    s = m.get("mcp_server")
    if s is None:
        return
    if not (
        isinstance(s, dict)
        and not set(s) - {"name", "args", "platforms", "needs", "blocked_tools"}
        and isinstance(s.get("name"), str)
        and re.fullmatch(r"orch-[a-z0-9-]{1,30}", s["name"])
        and _args_ok(s.get("args"))
        and all(
            isinstance(s.get(k, []), list)
            and all(isinstance(x, str) and re.fullmatch(r"[a-z0-9_-]{1,30}", x) for x in s.get(k, []))
            for k in ("platforms", "needs", "blocked_tools")
        )
    ):
        raise _bad("[mcp_server] has a name starting with orch-, args, and only known keys next to them")


def active(root: Path) -> dict[str, dict]:
    """The switch: listed in .orch/addons.json AND turned on by the user on this machine (consent record)."""
    return {k: v for k, v in listed(root).items() if consented(root, k)}


def _save_active(root: Path, a: dict[str, dict]) -> None:
    list_readable(root)  # never over a list that could not be read: `a` would lack its entries
    p = activation_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    procs.write_text_atomic(p, json.dumps({"active": a}, indent=2) + "\n")


def active_manifests(root: Path) -> dict[str, dict]:
    """Active add-ons that are also installed here (a switch without a package does nothing)."""
    names = active(root)
    found = discover() if names else {}
    return {n: found[n] for n in names if n in found}


def not_on_message(root: Path, name: str) -> str:
    from orch import addonown

    changed = addonown.changed_message(root, name)
    if changed:
        return changed
    if addonown.is_own(root, name) and name not in listed(root):
        return (
            f"{name} was made in this workspace and is not turned on here yet. A person turns it on: "
            "Settings, Add-ons, Made here, Turn on."
        )
    if name in listed(root):
        from orch import home as orch_home

        state, old = orch_home.binding_check(root)
        if state == "moved":
            return orch_home.moved_words(old)
        if state == "copy":
            return (
                f"This folder is a copy of {old}, so {name} is off here. Work in {old}, or turn it on here "
                f"too: orch addon add {name}"
            )
        here = f"Add-on {name} is listed for this workspace but not turned on here."
        bad = consent_problem(root)
        if bad and name not in bad["off"]:  # the record comes first: adding would be refused or not enough
            return f"{here} {bad['text']} {bad['fix']}"
        return f"{here} {bad['text'] + ' ' if bad else ''}Turn it on: orch addon add {name}"
    return f"The {name} add-on is not turned on in this workspace. Turn it on: orch addon add {name}"


def active_ext_schema(root: Path, name: str) -> dict | None:
    """The ticket_ext schema of an ACTIVE add-on, else None."""
    m = active_manifests(root).get(name)
    rel = m and (m.get("ticket_ext") or (m.get("ticket_fields") or {}).get("schema"))
    if not rel:
        return None
    return json.loads((m["dir"] / rel).read_text(encoding="utf-8"))


def _running_here(root: Path) -> set[str]:
    from orch import services  # services imports addons

    here = root.resolve()
    out = set()
    for e in services.running():
        try:
            if Path(e["workspace"]).resolve() == here:
                out.add(e["addon"])
        except (OSError, KeyError, TypeError):
            continue
    return out


ARG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}|--[a-z][a-z0-9-]{0,30}")
SETUP_TIMEOUT = 15 * 60


def _args_ok(args: object) -> bool:
    """The command after `orch <name>` a manifest names ([[selfcheck]] args, setup)."""
    return (
        isinstance(args, list)
        and 1 <= len(args) <= 6
        and all(isinstance(a, str) and ARG_RE.fullmatch(a) for a in args)
    )


def _check_setup(m: dict) -> None:
    """`setup`: the command orch runs once the add-on is turned on and after every update."""
    if "setup" in m and not _args_ok(m["setup"]):
        raise _bad('setup is the command after orch <name>, e.g. ["setup"]')


def run_setup(root: Path, names) -> list[str]:
    """Each add-on's `setup` (manifest), run after it is turned on here and after every update, so what it
    needs (a download) is there before its first use. One line each; a failure never fails either."""
    found = discover()
    lines = []
    for name in sorted(names):
        m = found.get(name)
        args = (m or {}).get("setup")
        if not args:
            continue
        again = " ".join(["orch", name, *args])
        print(f"Getting {name} ready ({again}) ...", file=sys.stderr, flush=True)
        env = _child_env(root, name)
        try:
            r = subprocess.run(  # noqa: S603 - our own interpreter and the add-on's module
                command(m, *args),
                cwd=root,
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=SETUP_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired):
            lines.append(f"{name} is not ready yet. Run: {again}")
            continue
        said = [ln.strip() for ln in f"{r.stdout}\n{r.stderr}".splitlines() if ln.strip()]
        last = said[-1].removeprefix("Refused: ") if said else ""
        if r.returncode == 0:
            lines.append(f"{name}: {last or 'ready.'}")
        else:
            lines.append(
                f"{name} is not ready yet: {last}" if last else f"{name} is not ready yet. Run: {again}"
            )
    return lines


def _check_selfcheck(m: dict, table: str = "selfcheck") -> None:
    """[[selfcheck]] of a manifest: what orch runs after an update to see the add-on still works. [[watch]]
    (same fields, and `status = true`: its line shows in `orch status`): what the watchdog runs every few
    minutes to see a failure (orch.watchdog)."""
    sc = m.get(table, [])
    if not isinstance(sc, list) or len(sc) > 3:
        raise _bad(f"{table} has at most 3 entries")
    for row in sc:
        args = row.get("args") if isinstance(row, dict) else None
        if (
            not isinstance(row, dict)
            or set(row) - {"label", "fails", "args", *(["status"] if table == "watch" else [])}
            or not isinstance(row.get("status", False), bool)
            or not _text_ok(row.get("label"), 40)
            or not _text_ok(row.get("fails"), 80)
            or not _args_ok(args)
        ):
            raise _bad(f"a [[{table}]] entry needs label, fails and args (the command after orch <name>)")
    m[table] = sc


MANAGER_TASK_ID = re.compile(r"[a-z][a-z0-9-]{0,23}")
MANAGER_LEVELS = ("off", "tell", "ask", "alone")


def _manager_setting_ok(row: dict) -> bool:
    """The switch the job had before the Manager, with the commands that turn it on and off: all or none."""
    if not {"setting", "on", "off"} & set(row):
        return True
    s = row.get("setting")
    if not isinstance(s, dict) or set(s) != {"where", "key", "default"} or not isinstance(s["default"], bool):
        return False
    key = {"workspace": r"[a-z_]{1,40}\.[a-z_]{1,40}", "computer": r"[a-z_]{1,40}"}.get(str(s["where"]))
    named = key is not None and isinstance(s["key"], str) and re.fullmatch(key, s["key"]) is not None
    return named and _args_ok(row.get("on")) and _args_ok(row.get("off"))


def _check_manager_task(m: dict) -> None:
    """[[manager_task]] of a manifest (ORCH-4698): a job of the add-on that is a task of the Manager while it
    is on (managerparts.py). Alone needs the job's own switch, Asks first the command that does it."""
    rows = m.get("manager_task", [])
    if not isinstance(rows, list) or len(rows) > 4:
        raise _bad("manager_task has at most 4 entries")
    need = {"id", "title", "does", "every", "levels", "look"}
    for row in rows:
        levels = row.get("levels") if isinstance(row, dict) else None
        if (
            not isinstance(row, dict)
            or not need <= set(row)
            or set(row) - need - {"may", "do", "setting", "on", "off"}
            or not isinstance(row["id"], str)
            or not MANAGER_TASK_ID.fullmatch(row["id"])
            or not _text_ok(row["title"], 60)
            or not _text_ok(row["does"], 200)
            or isinstance(row["every"], bool)
            or not isinstance(row["every"], int)
            or not 10 <= row["every"] <= 1440
            or not isinstance(levels, list)
            or levels != [k for k in MANAGER_LEVELS if k in levels]
            or not {"off", "tell"} <= set(levels)
            or ("ask" in levels) != ("do" in row)
            or ("alone" in levels) != ("setting" in row)
            or row.get("may", "tell") not in levels
            or row.get("may") == "alone"
            or not _args_ok(row["look"])
            or ("do" in row and not _args_ok(row["do"]))
            or not _manager_setting_ok(row)
        ):
            raise _bad(
                "a [[manager_task]] entry needs id, title, does, every (minutes), levels and look; asking "
                "needs do, doing it alone needs setting, on and off"
            )
    if len({r["id"] for r in rows}) != len(rows):
        raise _bad("two manager_task entries have the same id")
    m["manager_task"] = rows


def _check_setup_check(m: dict) -> None:
    """[[setup_check]] of a manifest (ORCH-4729): the add-on's own row in the setup check (setupcheck.py)."""
    rows = m.get("setup_check", [])
    if not isinstance(rows, list) or len(rows) > 2:
        raise _bad("setup_check has at most 2 entries")
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) != {"label", "args"}
            or not _text_ok(row["label"], 40)
            or not _args_ok(row["args"])
        ):
            raise _bad("a [[setup_check]] entry needs label and args (the command after orch <name>)")
    m["setup_check"] = rows


RUN_CARD_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,31}|--[a-z][a-z0-9-]{0,30}")
RUN_CARD_SLOT = re.compile(
    r"\{([a-z][a-z0-9_]{0,15})(?::([A-Za-z0-9][A-Za-z0-9_.-]{0,31}(?:\|[A-Za-z0-9][A-Za-z0-9_.-]{0,31}){0,11}))?\}"
)


def _check_run_card(m: dict) -> None:
    """[[run_card]] of a manifest: the exact `orch <name> ...` commands a run card may run for the person
    (runcard.py). `args` words are literal or a slot: {name} (one value) or {name:a|b} (one of these);
    `changes` (the add-on's words, may name a slot) and optional `undo` (words after orch <name>)."""
    rc = m.get("run_card", [])
    if not isinstance(rc, list) or len(rc) > 8:
        raise _bad("run_card has at most 8 entries")
    bad = "a [[run_card]] entry needs args (the command after orch <name>), changes and optionally undo"
    for row in rc:
        if not isinstance(row, dict) or set(row) - {"args", "changes", "undo"}:
            raise _bad(bad)
        args, undo = row.get("args"), row.get("undo", [])
        if (
            not isinstance(args, list)
            or not 1 <= len(args) <= 8
            or not isinstance(undo, list)
            or len(undo) > 8
        ):
            raise _bad(bad)
        slots = set()
        for a in args:
            if not isinstance(a, str):
                raise _bad(bad)
            if (s := RUN_CARD_SLOT.fullmatch(a)) and s.group(1) not in slots:
                slots.add(s.group(1))
            elif not RUN_CARD_WORD.fullmatch(a):
                raise _bad(bad)
        for a in undo:
            if not isinstance(a, str) or not (
                RUN_CARD_WORD.fullmatch(a) or ((s := RUN_CARD_SLOT.fullmatch(a)) and s.group(1) in slots
                                               and not s.group(2))
            ):  # fmt: skip
                raise _bad("a [[run_card]] undo uses plain words and the slots its args name")
        if not _text_ok(row.get("changes"), 120) or any(
            n not in slots for n in re.findall(r"\{([^}]*)\}", row["changes"])
        ):
            raise _bad("a [[run_card]] changes is one plain sentence that names only its own slots")
    m["run_card"] = rc


# The Chat's own note kinds (orch.session_steps); an add-on's chat_notes never take one of them.
CORE_NOTE_KINDS = frozenset("refused handover ticket review push sent secret".split())
NOTE_KIND_RE = re.compile(r"[a-z][a-z-]{1,23}")
NOTE_TAKES = frozenset({"url", "text", "line"})


def _check_chat_notes(m: dict) -> None:
    """chat_notes of a manifest (ORCH-3365): which of the add-on's own commands the Chat shows as a note when
    a helper ran it. `args` (the command after orch <name>, matched as the start of the command), `kind` (the
    note's kind, never one of the core's), `take` (url: the pull request link among its words; text: its first
    word that is no flag; line: the output line that holds `line`)."""
    rows = m.get("chat_notes", [])
    if not isinstance(rows, list) or len(rows) > 8:
        raise _bad("chat_notes has at most 8 entries")
    bad = "a chat_notes entry needs args (the command after orch <name>), kind and take (url, text or line)"
    for row in rows:
        if (
            not isinstance(row, dict)
            or set(row) - {"args", "kind", "take", "line"}
            or not _args_ok(row.get("args"))
        ):
            raise _bad(bad)
        kind, take = row.get("kind"), row.get("take")
        if not isinstance(kind, str) or not NOTE_KIND_RE.fullmatch(kind) or kind in CORE_NOTE_KINDS:
            raise _bad("a chat_notes kind is a short lowercase word the Chat does not use itself")
        if take not in NOTE_TAKES or (take == "line") != ("line" in row):
            raise _bad(bad)
        if take == "line" and not _text_ok(row["line"], 80):
            raise _bad("a chat_notes line is at most 80 plain characters")
    m["chat_notes"] = rows


def chat_notes() -> list[dict]:
    """The chat_notes of every installed add-on and of every add-on this orch ships (its catalog, so a line of
    a shipped add-on reads the same before it is installed here), each with `argv` = [<name>, *args] (the
    words after orch). An installed add-on's own manifest wins over the catalog."""
    found = {**bundled_manifests(), **discover()}
    return [
        {**row, "argv": [name, *row["args"]]}
        for name, m in sorted(found.items())
        for row in m.get("chat_notes", []) or []
        if isinstance(row, dict) and isinstance(row.get("args"), list)
    ]


def _row(name: str, m: dict, source: str, installed: bool, active: bool, running: bool) -> dict:
    # an add-on added from a folder keeps no tier, even when it has a shipped add-on's name
    t = tier_of(name) if source == "built-in" else {}
    out = m.get("outside")
    extra = (
        {
            "source": "git",
            "from": out["from"],
            "commit": out["commit"][:12],
            "permissions": {k: list((m.get("permissions") or {}).get(k, [])) for k in PERMISSION_KINDS},
        }
        if out
        else {}
    )
    return {**_row_base(name, m, source, installed, active, running, t), **extra}


def _row_base(name: str, m: dict, source: str, installed: bool, active: bool, running: bool, t: dict) -> dict:
    return {
        "name": name,
        "tier": t.get("tier"),
        "tier_why": t.get("why", ""),
        "suggested": t.get("suggested", False),
        "version": m["version"],
        "description": m["description"],
        "source": "built-in" if source == "built-in" else "local",
        "installed": installed,
        "active": active,
        "dashboard": m.get("dashboard"),
        "about": m.get("about"),
        "ticket_view": m["ticket_view"],
        "home_card": [dict(c) for c in m.get("home_card") or []],
        "ticket_panel": [dict(p) for p in m.get("ticket_panel") or []],
        "background": m["background"],
        "recommended": m["recommended"],
        "page": m.get("page"),
        "selfcheck": [dict(x) for x in m.get("selfcheck") or []],
        "running": running,
        "ticket_links": [dict(x) for x in m["ticket_links"]],
        "ticket_fields": m["ticket_fields_section"] if "ticket_fields_section" in m else fields.section(m),
        "acts": sorted(m["acts"]),
    }


def listing(root: Path, *, catalog: bool = False) -> list[dict]:
    """Only the installation catalog includes inactive core clients. Installed add-ons first (sorted), then
    shipped add-ons that are not installed yet (`installed: false`, never active or running), sorted by name.
    Never touches the network: the not-installed ones come from the local source folder, else from the bundle
    in the package; one that is in neither is left out of the list (it can still be added by name)."""
    act = active(root)
    reg = {e["name"]: e for e in registry()}
    up = _running_here(root)
    out = [
        _row(name, m, reg.get(name, {}).get("source", "built-in"), True, name in act, name in up)
        for name, m in sorted(discover().items())
        if catalog or name not in CORE_ADDONS or name in act
    ]
    for r in out:  # an add-on from a link keeps the version before its last update (ORCH-4320)
        if r.get("source") == "git":
            r["can_go_back"] = isinstance(reg.get(r["name"], {}).get("previous"), dict)
    out = _own_rows(root, out, reg, act)
    for name, m in sorted(shipped_available(fetch=False).items()):
        out.append(_row(name, m, "built-in", False, False, False))
    return out


def _own_rows(root: Path, out: list[dict], reg: dict, act: dict) -> list[dict]:
    """Add-ons made in a workspace (ORCH-4321): only this workspace's, each with `source: own` and `own`
    {state: on | off | new | changed | broken, made, hash, problem}. One that was never turned on here is
    listed from its folder's manifest (read, never run)."""
    from orch import addonown

    mine = set(addonown.names(root))

    def foreign(r: dict) -> bool:
        own = (reg.get(r["name"]) or {}).get("own")
        return isinstance(own, dict) and not addonown._same_ws(own.get("workspace"), root)

    out = [r for r in out if not foreign(r)]
    have = {r["name"]: r for r in out}
    for name in sorted(mine):
        r = have.get(name)
        e = reg.get(name) or {}
        if r is not None and not isinstance(e.get("own"), dict):
            continue  # the name is taken by another add-on on this computer: that one is listed
        info: dict = {"state": addonown.state(root, name), "made": addonown.made_by(root, name)}
        try:
            m, _files, h = addonown.read_folder(root, name)
            info["hash"] = h
        except Refused as x:
            m = None
            info.update(state="broken", problem=str(x).removeprefix("Refused: ")[:300])
        taken = addonown.clash(root, name)
        if taken and info["state"] != "broken":  # shown before anyone clicks Turn on
            info.update(state="broken", problem=taken)
        if r is None:
            if m is None:
                continue
            r = _row(name, m, "own", True, False, False)
            out.append(r)
        r["source"] = "own"
        r["tier"] = None
        r["permissions"] = {
            k: list(((m or {}).get("permissions") or {}).get(k, [])) for k in PERMISSION_KINDS
        }
        r["own"] = info
    return out


def docs_rows(root: Path) -> list[dict]:
    """The Documentation page's add-on part (orch.docs.collect): every installed add-on, then the shipped ones
    not installed yet (shown as off), each with its checked docs pages. Never touches the network."""
    act, up = active(root), _running_here(root)
    rows = [
        {
            "name": n,
            "active": n in act,
            "running": n in up,
            "background": m["background"],
            "docs_pages": m.get("docs_pages") or [],
        }
        for n, m in sorted(discover().items())
    ]
    have = {r["name"] for r in rows}
    rows += [
        {
            "name": n,
            "active": False,
            "running": False,
            "background": m["background"],
            "docs_pages": m.get("docs_pages") or [],
        }
        for n, m in sorted(shipped_available(fetch=False).items())
        if n not in have
    ]
    return rows


# ---------------------------------------------------------------- dispatch


def orch_bin() -> str:
    me = Path(sys.argv[0])
    if me.name.startswith("orch") and me.is_file():
        return str(me.resolve())
    return shutil.which("orch") or "orch"


def _child_env(root: Path, name: str) -> dict[str, str]:
    """The environment of an add-on's process. PYTHONIOENCODING=utf-8: on Windows a piped stdout otherwise
    takes the code page (cp1252), and an add-on printing JSON with ensure_ascii=False then dies on the first
    character outside it (a lesson with an arrow: exit 1, page and self-check fail; ORCH-2968). orch's own
    output is UTF-8 too (cli.main), so readers decode one encoding."""
    env = {
        **os.environ,
        "ORCH_ADDON": name,
        "ORCH_ROOT": str(root),
        "ORCH_BIN": orch_bin(),
        "PYTHONIOENCODING": "utf-8",
    }
    return addon_env(discover().get(name), env) if _outside(name) else env


def _outside(name: str) -> bool:
    return any(
        e["name"] == name and (e.get("env") is not None or e.get("own") is not None)
        for e in registry(ships_check=False)
    )


def outside_manifests() -> dict[str, dict]:
    """For commands outside a workspace: the installed add-ons (discover) plus every shipped add-on that is in
    orch's own environment without being added through orch. A fleet server's shared orch gets its add-ons
    from its lock file as root, never through `orch addon add` (found on a Debian 13 test VM, ORCH-4477).
    Only their outside_workspace words run, and as root only from root-owned files (_machine_ok)."""
    found = dict(discover())
    eps = _entry_points()
    eps = list(eps.items()) if isinstance(eps, dict) else list(eps)
    names = [n for n, _ in eps]
    for name, module in eps:
        if name in found or name not in SHIPPED_ADDONS or names.count(name) > 1:
            continue
        f = _manifest_file(module)
        try:
            m = parse_manifest(f) if f is not None else None
        except Refused:
            m = None
        if m and m["name"] == name and m["run"] == module and m.get("outside_workspace"):
            found[name] = m
    return found


def word_owner(word: str, found: dict[str, dict] | None = None) -> str | None:
    """The shipped add-on that brings the extra top-level word (`commands`), when exactly one does; two that
    claim it are refused with both names (no silent pick)."""
    found = discover() if found is None else found
    owners = sorted(n for n, m in found.items() if word in m.get("commands", ()) and n in SHIPPED_ADDONS)
    if len(owners) > 1:
        raise Refused(f"'orch {word}' is brought by more than one add-on ({', '.join(owners)}). "
                      f"Use the add-on's own name: orch {owners[0]} {word} ...")  # fmt: skip
    return owners[0] if owners else None


def in_workspace(root: Path | None) -> bool:
    """A workspace for the add-on switch: the folder has .orch/ (an .agents/ folder alone, as in a home
    folder of an agent tool, is no workspace)."""
    return root is not None and (Path(root) / ".orch").is_dir()


def _machine_ok(m: dict) -> None:
    """Run as root outside a workspace: only from root-owned files no one else can change."""
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    for p in (Path(m["dir"]), Path(python_of(m)).resolve()):
        for q in (p, *p.parents):
            try:
                st = q.stat()
            except OSError:
                break
            if st.st_uid != 0 or st.st_mode & 0o022:
                raise Refused(f"orch runs {m['name']} as root only from root-owned files no one else can "
                              f"change: {q} is not. Install orch as root (fleet: /opt/orch).")  # fmt: skip
            if q == q.parent:
                break


def _dispatch_outside(name: str, m: dict, argv: list[str]) -> int:
    """An `outside_workspace` command where the folder is no workspace: from /, without ORCH_ROOT; as root
    isolated from the environment's Python settings (-I)."""
    _machine_ok(m)
    env = {k: v for k, v in os.environ.items() if k != "ORCH_ROOT"}  # as root, -I ignores PYTHON* settings
    env.update({"ORCH_ADDON": name, "ORCH_BIN": orch_bin(), "PYTHONIOENCODING": "utf-8"})
    root_user = hasattr(os, "geteuid") and os.geteuid() == 0
    cmd = [python_of(m), *(["-I"] if root_user else []), "-P", "-m", m["run"], *argv]
    return subprocess.run(cmd, cwd="/", env=addon_env(m, env)).returncode


def dispatch(root: Path, name: str, argv: list[str]) -> int:
    """`orch <name> <args>`: refused unless active here, then `python -m <run> <args>` in a subprocess. An
    add-on's `outside_workspace` words also run where the folder is no workspace (ORCH-4479)."""
    from orch import service_guard

    if name not in active(root) and not in_workspace(root):
        m = outside_manifests().get(name)
        if m and argv[:1] and argv[0] in m.get("outside_workspace", ()):
            return _dispatch_outside(name, m, argv)
    # every word that can be the subcommand: an option in front never hides it from a check (ORCH-5414)
    lines = service_guard.addon(root, name, argv)
    if name not in active(root):
        raise Refused(not_on_message(root, name))
    m = discover().get(name)
    if m is None:
        raise Refused(f"The {name} add-on is turned on here but is not installed. Run: orch addon add {name}")
    env = _child_env(root, name)
    # -P: the folder we run in is never put on the import path (a planted module there cannot take over)
    cmd = command(m, *argv)
    if any(line[0] in ("start", "restart") for line in lines):
        code = _start_detached(root, name, cmd, env)
        if code == 0 and m.get("background"):
            from orch import services

            services.note_started(root, name)  # in the list of what runs, as after `orch start` (#6761)
        return code
    # the verb too is read behind options (`act --json on`)
    verbs = [v[0] for line in lines if line[0] == "act" for v in service_guard.addon_lines(line[1:])]
    for verb in verbs:
        if verb in m.get("acts", {}):
            _people_only(name, m["acts"][verb], verb, argv)
    if "refresh" in verbs and "refresh" in m.get("acts", {}):
        return _refresh(root, name, cmd, env, argv)
    try:
        return subprocess.run(cmd, cwd=root, env=env, **_persons_click(name, env)).returncode
    finally:
        if argv[:1] not in (["needs"], ["view"]):
            from orch import needs

            needs.ask_again(root, name)  # the command may have settled what it said it needs (ORCH-5741)


def _persons_click(name: str, env: dict[str, str]) -> dict:
    """The pipe with the page's one-time person grant (renew.hand_over) goes on to the add-on it is for:
    without it the add-on takes the person's click for a helper's (ORCH-5235). Only to orch's own add-ons."""
    from orch import renew

    fd = env.get(renew.GRANT_ENV + "_FD", "")
    if not fd.isdigit() or os.name == "nt" or name not in SHIPPED_ADDONS or _outside(name):
        return {}
    try:
        os.fstat(int(fd))
    except OSError:  # used up by this command already
        return {}
    return {"pass_fds": (int(fd),)}


def _start_detached(root: Path, name: str, cmd: list[str], env: dict[str, str]) -> int:
    """`orch <add-on> start`: like `orch start`, never with the terminal's environment and, where the computer
    has one, under its service manager, so the add-on outlives the terminal (ORCH-3317)."""
    from orch import detach, launchenv

    env = launchenv.service_env(env, launchenv.own_dirs(env.get("ORCH_BIN", "")))
    try:
        done = detach.run(cmd, root, env, 120)
    except detach.TimedOut:
        raise Refused(f"'{name} start' did not answer within 120 seconds.") from None
    if done is None:
        return subprocess.run(cmd, cwd=root, env=env).returncode
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


def _by_arg(argv: list[str]) -> str | None:
    """The actor an act's arguments name, in both forms a parser reads: `--by X` and `--by=X` (the last one
    wins, as in a parser). Only the part before a lone `--` counts: after it come the act's own values."""
    head = argv[: argv.index("--")] if "--" in argv else argv
    found = None
    for i, a in enumerate(head):
        if a == "--by" and i + 1 < len(head):
            found = head[i + 1]
        elif a.startswith("--by="):
            found = a[len("--by=") :]
    return found


def _people_only(name: str, act: dict, verb: str, argv: list[str]) -> None:
    """An act declared who = "people" runs only for a person: an agent tool in the environment counts as an
    agent whatever --by says (the dashboard strips it from its own child processes)."""
    from orch import tickets

    by = tickets.current_actor(_by_arg(argv))
    if act.get("who") == "people" and (tickets.agent_tool() or not by.startswith("human:")):
        raise Refused(f"Only a person runs {name} {verb}. Ask the user to do it on the dashboard page.")


def _refresh(root: Path, name: str, cmd: list[str], env: dict, argv: list[str]) -> int:
    """`orch <name> act refresh [--by X] [--json] -- <ticket>`: the add-on looks its references up and prints
    ONE JSON object `{ticket, refs: [{url, title?, status?, thumb?}], ext?: {<name>: {...}}, say?}`; core
    merges it into the ticket (tickets.merge_refresh) and says what changed.
    The add-on never writes the ticket itself."""
    from orch import refs, tickets

    rest = argv[argv.index("--") + 1 :] if "--" in argv else []
    if len(rest) != 1:
        raise Refused(f"Say which ticket: orch {name} act refresh -- <ticket>")
    tid = tickets.resolve(root, rest[0])
    by = tickets.current_actor(_by_arg(argv))
    act = discover()[name]["acts"]["refresh"]
    # like cli_config._actor: an agent tool in the environment counts as an agent whatever --by says
    if act["who"] == "people" and (tickets.agent_tool() or not by.startswith("human:")):
        raise Refused(
            f"Only a person runs the {name} refresh. Ask the user to click Refresh on the ticket page."
        )
    # stderr stays out of the answer (a chatty add-on must not break --json)
    r = subprocess.run(
        cmd, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8"
    )
    if r.returncode != 0:
        sys.stdout.write(r.stdout)
        return r.returncode
    try:
        out = json.loads(r.stdout)
    except ValueError:
        raise Refused(f"The {name} add-on answered something orch cannot read.") from None
    if isinstance(out, dict) and out.get("ticket") and tickets.resolve(root, str(out["ticket"])) != tid:
        raise Refused(f"The {name} add-on answered for another ticket.")
    writes = act["writes"] or ["refs", f"ext.{name}"]  # what the manifest says the refresh may change
    if isinstance(out, dict):
        out = {
            **out,
            "refs": out.get("refs") if "refs" in writes else [],
            "ext": out.get("ext") if f"ext.{name}" in writes else {},
        }
    t, changes = tickets.merge_refresh(root, tid, name, out, by, active_ext_schema(root, name))
    say = out.get("say") if isinstance(out.get("say"), str) else ""
    say = refs.one_line(say, 300)
    key = t.get("key") or t["id"]
    if "--json" in argv:
        print(json.dumps({"ticket": t["id"], "key": key, "changes": changes, "say": say}, ensure_ascii=False))
        return 0
    if not changes:
        print(f"{key}  {say or 'Nothing to update.'}")
        return 0
    for c in changes:
        old, new = (refs.one_line("-" if x in (None, "") else x, 120) for x in (c["old"], c["new"]))
        what = f"{refs.one_line(c['name'])}  {c['field']}" if c["what"] == "link" else c["field"]
        print(f"{key}  {what}: {old} → {new}")
    if say:
        print(say)
    return 0


def scheduled_by_addon(ticket: dict) -> bool:
    """An add-on starts this ticket on its own schedule (a repeat or a script in its `ext` part): the
    dispatcher leaves it alone (ORCH-507). Here, not in the dispatcher: core text names no add-on field."""
    return any(
        isinstance(v, dict) and (v.get("recurring") or v.get("cron"))
        for v in (ticket.get("ext") or {}).values()
    )


def name_width(names) -> int:
    """Width of an add-on name column: at least 12, and always 2 spaces after the longest name."""
    return max([12, *(len(n) + 2 for n in names)])


def help_lines(root: Path) -> list[str]:
    found = sorted(active_manifests(root).items())
    w = name_width(n for n, _ in found)
    return [f"  {n:<{w}}{m['description']}" for n, m in found]


# ---------------------------------------------------------------- add / remove / uninstall


def _is_path(source: str) -> bool:
    return source.startswith((".", "/", "~")) or "/" in source or "\\" in source


def consent_text(m: dict, local: bool) -> str:
    lines = [f"{m['name']} {m['version']}: {m['description']}"]
    if local:
        lines.append("Source: local folder (not checked by orch). It runs code on this computer.")
    lines.append(f"Adds the command: orch {m['name']}")
    lines.append(f"Adds a skill and an entry in the local orch instructions: orch-{m['name']}")
    if "ticket_ext" in m or m.get("ticket_fields"):
        lines.append(f"Stores data on tickets under: ext.{m['name']}")
    if m.get("ticket_links"):
        lines.append("Knows these references: " + ", ".join(k["label"] for k in m["ticket_links"]))
    if m.get("dashboard"):
        lines.append(f"Adds a dashboard tab: {m['dashboard']['label']}")
    if m["background"]:
        lines.append("Runs a background process.")
    return "\n".join(lines)


def _add_line(asked: list[str]) -> str:
    return shlex.join(["orch", "addon", "add", *asked, "--yes"])


def _confirm(m: dict, local: bool, yes: bool, asked: list[str]) -> None:
    """`asked`: the names as they were typed, for the line to run when nobody can be asked here."""
    text = consent_text(m, local)
    if yes:
        print(text)
        return
    if not term.is_terminal(sys.stdin):
        err = Refused(f"{text}\n\nTo add {'it' if len(asked) == 1 else 'them'}, run: {_add_line(asked)}")
        err.confirm = True
        raise err
    sys.stderr.write(text + "\nAdd it? [y/N] ")
    sys.stderr.flush()
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise Refused("Not confirmed. Nothing was changed.")


def _no_such_addon(name: str) -> Refused:
    return Refused(f"There is no add-on '{name}'. See the add-ons: orch addon list")


def preview_builtin(name: str) -> dict:
    """The manifest of a built-in add-on that is not installed yet, so the user sees what it adds before
    saying yes: its package alone (no dependencies) is fetched into a temp folder; nothing is installed."""
    uv = _which_uv()
    if not uv:
        raise Refused("uv is not installed. Run the orch install script first.")
    with tempfile.TemporaryDirectory(prefix="orch-preview-") as tmp:
        r = subprocess.run(
            [
                uv,
                "pip",
                "install",
                "--quiet",
                "--no-deps",
                "--python",
                sys.executable,
                "--target",
                tmp,
                spec(f"workspace-addons/{name}"),
            ],
            text=True,
            capture_output=True,
        )
        if r.returncode != 0:
            raise Refused(f"There is no built-in add-on '{name}' (or it could not be fetched).")
        return folder_manifest(Path(tmp))


def reexec(args: list[str]) -> None:
    """Run the freshly installed orch for the project step (this process still runs the old code).
    Tests replace this with an in-process call."""
    r = subprocess.run([sys.executable, "-I", "-P", "-m", "orch", *args], text=True, stdout=subprocess.PIPE)
    sys.stdout.write(r.stdout)  # through our stdout, so a caller that redirects it (init --json) stays clean
    if r.returncode != 0:
        raise Refused("The project step failed (see above).")


class _Batch:
    def __init__(self, root: Path, names=()):
        self.root = root.resolve()
        self.items: list[tuple[dict, list[list[str]]]] = []  # to install: (registry entry, its turn-on step)
        self.turn_on: list[tuple[str, list[str]]] = []  # installed already (or part of orch): turn on only
        self.planned = set(names)  # every name of this run: a needed add-on picked with it counts
        self.requires: dict[str, list[str]] = {}  # what each collected add-on needs (from its manifest)


# A ContextVar, not a module global: another thread (e.g. a dashboard hand-off) never joins this batch.
# Asyncio tasks inherit this value: keep the scope synchronous and do not spawn tasks inside it.
_BATCH: contextvars.ContextVar[_Batch | None] = contextvars.ContextVar("orch_addon_batch", default=None)


def _batch_for(root: Path) -> _Batch | None:
    b = _BATCH.get()
    return b if b is not None and b.root == root.resolve() else None


def _busy_refusal() -> Refused:
    return Refused(
        "An add-on install or update is still finishing in the background. "
        f"Try again in a minute. Log: {winfinish_log()}"
    )


def winfinish_log() -> Path:
    from orch import winfinish

    return winfinish.log_path(home())


def display_title(name: str) -> str:
    """What a person reads for an add-on: its dashboard label (installed, or as shipped with this orch),
    else its name capitalised."""
    try:
        m = discover().get(name) or bundled_manifests().get(name)
    except Exception:  # noqa: BLE001 - a label is never worth a failure
        m = None
    label = ((m or {}).get("dashboard") or {}).get("label") if isinstance(m, dict) else None
    if isinstance(label, str) and label.strip():
        return label.strip()[:40]
    return name[:1].upper() + name[1:]


def requires_of(name: str, m: dict | None = None) -> list[str]:
    """The add-ons `name` needs: from its manifest when known (installed, or as shipped with this orch)."""
    if m is None:
        try:
            m = discover().get(name) or bundled_manifests().get(name)
            base = Path(repo()) / "workspace-addons" / name if _is_local(repo()) else None
            if m is None and base is not None and base.is_dir():
                m = folder_manifest(base)
        except Exception:  # noqa: BLE001 - unknown: the project step checks it again
            m = None
    rq = (m or {}).get("requires") if isinstance(m, dict) else None
    return [r for r in rq if isinstance(r, str)] if isinstance(rq, list) else []


def _needs_sentence(name: str, missing: list[str]) -> str:
    from orch import addonjob

    t, me = [addonjob.title(n) for n in missing], addonjob.title(name)
    return f"{me} needs {addonjob._join(t)}. Add {'it' if len(t) == 1 else 'them'} together with {me}."


def _check_batch_requires(root: Path, names) -> None:
    """A run of several add-ons: each one's needed add-ons are on already or picked in the same run."""
    have = set(active(root)) | set(names)
    for n in names:
        missing = [r for r in requires_of(n) if r not in have]
        if missing:
            raise Refused(_needs_sentence(n, missing))


def _turn_on(step: list[str]) -> None:
    """Run one turn-on step (`addon add <name> --project-only`) with the new code; the job sees it."""
    from orch import addonjob

    key = f"on:{step[2]}" if step[:2] == ["addon", "add"] and len(step) > 2 else None
    if key:
        addonjob.progress(key, "running")
    reexec(step)
    if key:
        addonjob.progress(key, "done")


def _ordered_steps(batch: _Batch) -> list[list[str]]:
    """The turn-on steps of a batch, every needed add-on before the one that needs it."""
    from orch import addonjob

    steps = {c["name"]: th for c, th in batch.items}
    steps.update({n: [t] for n, t in batch.turn_on})
    names = addonjob.ordered(list(steps), {n: batch.requires.get(n) or requires_of(n) for n in steps})
    return [t for n in names for t in steps[n]]


@contextlib.contextmanager
def batch_install(root: Path, names=()):
    """Several add() calls, ONE reinstall. On Windows each reinstall is a background finisher and a second one
    is refused while the first runs, so a loop of add() calls only got its first add-on. In this block
    add() only collects; when the block ends without an error, one reinstall installs them all.
    The refusals that do not depend on the add-ons (tool folder change, a finisher still running) come first,
    before anything is confirmed or recorded. If the install fails, the consents of this batch are dropped and
    whatever it already turned on is turned off again (never anything that was on before).
    `names`: every add-on of this run, when known up front (orch addon add a b c): a needed add-on picked in
    the same run counts as there, and one that is neither on nor picked is refused before anything starts.
    The turn-on steps run with every needed add-on first."""
    from orch import addonjob, winfinish

    if _BATCH.get() is not None:
        raise RuntimeError("batch_install does not nest")
    tool_env_change_ok()
    if winfinish.needed() and winfinish.pending(home()):
        raise _busy_refusal()
    if names:
        _check_batch_requires(root, names)
    before = set(active(root))
    batch = _Batch(root, names)
    token = _BATCH.set(batch)
    try:
        yield
    finally:
        _BATCH.reset(token)
    if not batch.items and not batch.turn_on:
        return
    taken = {c["name"] for c, _ in batch.items}
    every = taken | {n for n, _ in batch.turn_on}
    then = _ordered_steps(batch)
    try:
        if not batch.items:  # nothing to install: turn them on with the code that runs now
            addonjob.progress("ready", "done")
            for t in then:
                _turn_on(t)
            lines = _start_added(root, sorted(every))
            if lines:
                _say("\n".join(lines))
            return
        final = [e for e in registry() if e["name"] not in taken] + [c for c, _ in batch.items]
        for name in sorted(taken):
            record_consent(root, name, final)
        _reinstall(
            final,
            save=True,
            then=then,
            root=root,
            done=f"{', '.join(sorted(taken))} installed and turned on",
            consents=sorted(every - before),  # a failed Windows finisher drops them, like the except below
            start=sorted(every),
        )
    except Exception as e:
        addonjob.failing()
        undone = []
        for name in sorted(every - before):
            with contextlib.suppress(Exception):
                if name in active(root):  # its project step ran before the failure
                    addonjob.rollback("running")
                    remove(root, name)
                    undone.append(name)
            with contextlib.suppress(Exception):
                drop_consent(root, name)
        e.undone = undone  # type: ignore[attr-defined]  # init tells the person what was turned off again
        raise


def batched(root: Path) -> set[str]:
    """Names collected by this root's running batch_install (installed together when it ends)."""
    b = _batch_for(root)
    return {c["name"] for c, _ in b.items} if b else set()


def add(
    root: Path,
    source: str,
    yes: bool = False,
    project_only: bool = False,
    asked: list[str] | None = None,
) -> None:
    """Install (if needed) and turn on in this workspace. `source` = built-in name or ./folder.
    `asked` = every name of the same command (several at once), default only this one."""
    asked = asked or [source]
    note = ignored_source_note()
    if note and note not in _NOTES_SHOWN:  # once per command: init turns on many add-ons in one process
        _NOTES_SHOWN.add(note)
        print(note, file=sys.stderr)
    meant = _named_like_page(source)
    if meant and source not in CORE_ADDONS and not any(e["name"] == source for e in registry()):
        raise Refused(f"The add-on shown as {source} is named {meant}. Turn it on: orch addon add {meant}")
    if project_only:
        if not consented(root, source):
            raise Refused(not_on_message(root, source))
        _activate(root, source)
        return
    batch = _batch_for(root)
    if source in CORE_ADDONS:  # part of orch: nothing to install
        _check_requires(root, core_manifests()[source])
        _confirm(core_manifests()[source], False, yes, asked)
        record_consent(root, source)
        if batch is not None:  # turned on with the others, in the order their needs say
            batch.turn_on.append((source, ["addon", "add", source, "--project-only"]))
            batch.requires[source] = requires_of(source, core_manifests()[source])
            return
        _activate(root, source)
        print(f"{source} is turned on in this workspace.")
        return
    reg = registry()
    if batch is not None:  # add-ons collected earlier in this batch count as installed
        got = {c["name"] for c, _ in batch.items}
        reg = [e for e in reg if e["name"] not in got] + [c for c, _ in batch.items]
    if _is_path(source):
        folder = Path(source).expanduser().resolve()
        if not _local_add_ok():
            raise Refused(
                "An add-on from a folder runs inside orch itself, so only you can allow it: "
                "do it in the dashboard."
            )
        origin = None
        if _LOCAL_ADD_PROVEN is not None:  # a person's hand-off: install from the snapshot they allowed
            from orch import addonsnap

            snap = prepare_local_add(root, folder)
            if snap["hash"] != _LOCAL_ADD_PROVEN:
                raise Refused("This add-on changed since you allowed it. Ask for it again.")
            if not addonsnap.verify(Path(snap["snapshot"]), snap["hash"]):
                raise Refused("The saved copy of this add-on was changed. Ask for it again.")
            addonsnap.allow(guarded_home_of(root), snap["hash"])  # only inside trusted_local_add
            origin, folder = folder, Path(snap["snapshot"])
        if not (folder / "pyproject.toml").is_file():
            raise Refused(f"{folder} is not an add-on folder (no pyproject.toml).")
        m = folder_manifest(folder)
        _check_requires(root, m)
        _confirm(m, True, yes, asked)
        entry = {"name": m["name"], "source": str(folder), "version": m["version"]}
        if origin is not None:  # bound to the snapshot's content hash: later reinstalls re-check it
            entry.update({"approved": True, "hash": _LOCAL_ADD_PROVEN, "folder": str(origin)})
    else:
        name = source
        if not NAME_RE.match(name) or name in RESERVED:
            raise Refused(f"'{name}' is not an add-on name.")
        known = next((e for e in reg if e["name"] == name), None)
        if known:
            entry = known
            m = discover().get(name)
            if m:
                _check_requires(root, m)
                _confirm(m, known["source"] != "built-in", yes, asked)
        else:
            base = Path(repo()) / "workspace-addons" / name if _is_local(repo()) else None
            if base is not None:
                if not base.is_dir():
                    raise _no_such_addon(name)
                m = folder_manifest(base)
                _check_requires(root, m)
                _confirm(m, False, yes, asked)
            elif SHIPPED_ADDONS and name not in SHIPPED_ADDONS and name not in (_source_catalog() or ()):
                raise _no_such_addon(name)  # a newer orch may ship it: its catalog was asked first
            elif yes:
                m = None
            elif not term.is_terminal(sys.stdin):
                err = Refused(f"To install the built-in add-on {name}, run: {_add_line(asked)}")
                err.confirm = True
                raise err
            else:
                m = preview_builtin(name)
                _confirm(m, False, False, asked)
            entry = {"name": name, "source": "built-in", "version": m["version"] if m else UNKNOWN_VERSION}
    then = [["addon", "add", entry["name"], "--project-only"]]
    if batch is not None and m is not None:
        batch.requires[entry["name"]] = requires_of(entry["name"], m)
    # shared: no tool folder of its own, or one this user may not change (a fleet server's /opt/orch venv
    # has no installer record, so it reads as a normal install; found on a Debian 13 harness VM, ORCH-4482)
    shared = (_reinstall_plan() is None or not _tool_env_writable()) and not _reinstall_anywhere()
    if entry not in reg and entry["source"] == "built-in" and shared:
        # one orch for every user of a server (fleet): the add-on came with that install, which no user may
        # change, so it is only recorded here (a reinstall would be refused)
        found = _preinstalled(entry)
        if found is not None:
            entry = {**entry, "version": found["version"]}
            _save_registry([e for e in registry(ships_check=False) if e["name"] != entry["name"]] + [entry])
            reg = registry()
        elif _reinstall_plan() is not None:  # a tool folder this user may not change: say so, try nothing
            raise Refused(
                f"{entry['name']} is not in the orch this computer shares, and only its admin can add it "
                "(on a fleet server: list it in the fleet file and run orch fleet apply)."
            )
    if entry not in reg or entry["name"] not in discover():  # new, changed, or its package is gone
        new = [e for e in reg if e["name"] != entry["name"]] + [entry]
        if batch is not None:  # collected: batch_install records the consents and installs once
            batch.items[:] = [(c, t) for c, t in batch.items if c["name"] != entry["name"]] + [(entry, then)]
            return
        # before the install: its follow-up step (now, or in the Windows finisher) needs the consent. If the
        # install fails, the record does not match the unchanged registry, so it turns nothing on.
        record_consent(root, entry["name"], new)
        _reinstall(
            new,
            save=True,
            then=then,
            root=root,
            done=f"{entry['name']} installed and turned on",
            start=[entry["name"]],
        )
        return
    record_consent(root, entry["name"])
    if batch is not None:  # installed already: turned on with the others, in the order their needs say
        keep = [(n, t) for n, t in batch.turn_on if n != entry["name"]]
        batch.turn_on[:] = [*keep, (entry["name"], then[0])]
        return
    from orch import addonjob

    addonjob.progress("ready", "done")
    _turn_on(then[0])
    lines = _start_added(root, [entry["name"]])  # turned on again: its background service runs at once
    if lines:
        _say("\n".join(lines))


def _check_requires(root: Path, m: dict) -> None:
    batch = _batch_for(root)
    have = set(active(root)) | (batch.planned if batch is not None else set())
    missing = [r for r in m.get("requires", []) if r not in have]
    if missing and batch is not None and batch.planned:
        raise Refused(_needs_sentence(m["name"], missing))
    if missing:
        raise Refused(
            f"{m['name']} needs {', '.join(missing)} to be on first. Turn it on: orch addon add {missing[0]}"
        )


def _activate(root: Path, name: str) -> None:
    m = discover().get(name)
    if m is None:
        raise Refused(f"The add-on '{name}' is not installed or its {MANIFEST} is not valid.")
    _check_requires(root, m)
    list_readable(root)  # before the skill and the instruction files change
    _apply_project(root, m)
    _set_gitignore(root, name, m["gitignore"])
    a = listed(root)
    prev = a.get(name, {})
    a[name] = {"version": m["version"], "activated_at": prev.get("activated_at") or _now()}
    _save_active(root, a)
    from orch import addonmoved

    addonmoved.turned_on(root, name)
    skillrender.refresh_skills(root)
    for line in run_setup(root, [name]):
        _say(line)
    if name == "relay":  # on again, still connected: its list of workspaces went with the skill folder
        from orch import relay

        line = relay.relist_if_missing(root)
        if line:
            print(line)


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _apply_project(root: Path, m: dict) -> None:
    name, base = m["name"], m["dir"]
    skill = base / m["skill"]
    skills.install_skill(root, f"orch-{name}", skill)
    body = skills.read_block(skill, f"orch-{name}", base / m["agents_block"])
    skills.set_block(root, name, body, addon=True)
    skillrender.render_installed(root, name, skill)
    skills.apply_agent_files(root)


_ORCH_STATE = {"tickets", "config.toml", "addons.json", "ticket-counter.json"}  # the team's workspace state


def _check_ignore_line(name: str, ln: str) -> None:
    """Allowlist: the first folder or file name of the line is literal (no glob characters), so a line can
    name a place but never sweep across the workspace; and nothing may hide .orch or the team's ticket files
    (compared without case, as on macOS and Windows, and without surrounding spaces)."""
    bad = Refused(
        f"The add-on '{name}' asks to hide '{ln}' from git. That is not allowed; nothing was changed."
    )
    parts = [p for p in ln.strip().strip("/").split("/") if p not in ("", ".")]
    if not parts or any(c in parts[0] for c in "*?[]\\{}") or parts[0].strip() != parts[0]:
        raise bad
    if parts[0].lower().strip() == ".orch":
        seg = parts[1].lower().strip() if len(parts) > 1 else ""
        if not seg or any(
            fnmatch.fnmatchcase(state, seg) for state in _ORCH_STATE
        ):  # a glob that can hit one
            raise bad


def _set_gitignore(root: Path, name: str, lines: list[str]) -> None:
    """The add-on's lines live in their own block of .git/info/exclude (local; the team's .gitignore stays
    untouched); no lines = block removed."""
    from orch import harness

    for ln in lines:
        _check_ignore_line(name, ln)
    lines = [ln.strip() for ln in lines]
    harness.exclude_set(root, f"addon-{name}", lines)


def _remove_skill_folders(root: Path, name: str) -> None:
    """Exactly orch-<name>: never a neighbour such as orch-<name>-x (another add-on or the user's skill)."""
    skills.remove_skill(root, f"orch-{name}")


def _run_leave(root: Path, name: str, m: dict, *more: str) -> tuple[int, str] | None:
    """`orch <name> leave --json` in its own process: (exit code, stdout), None when it could not run. Its
    output is UTF-8 whatever the code page (_child_env): the line names what it removed (ORCH-5619)."""
    env = addon_env(m, _child_env(root, name))
    try:
        r = subprocess.run(
            command(m, "leave", *more, "--json"),
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=600,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.returncode, r.stdout or ""


def leave(root: Path, name: str) -> str | None:
    """`orch uninstall`: an add-on with `leave = true` removes what it put on this computer outside the
    workspace folder for this workspace (a service entry, a scheduled task) and stops what it started there,
    before orch is taken away (ORCH-3664). Returns its one line, None when it has no leave step. Refused with
    its own next step when it cannot: nothing else has changed yet then."""
    m = discover().get(name) if consented(root, name) else None  # never run a package nobody turned on here
    if m is None or not m.get("leave"):
        return None
    r = _run_leave(root, name, m)
    said = None
    if r is not None:
        try:
            data = json.loads(r[1].strip().splitlines()[-1]) if r[1].strip() else {}
        except ValueError:
            data = {}
        said = (data.get("error") or data.get("next")) if isinstance(data, dict) else None
    if r is None or r[0] != 0:
        raise Refused(
            str(said or f"The {name} add-on could not remove what it runs on this computer.")
            + ("" if said else f" Look with: orch {name} --help, then run orch uninstall again.")
        )
    return str(said) if said else None


def _left_path(root: Path) -> Path:
    return root / ".orch" / "run" / "addons-left.json"


def _left_read(root: Path) -> dict[str, list[str]]:
    try:
        data = json.loads(_left_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {
        k: [str(n) for n in v]
        for k, v in data.items()
        if isinstance(k, str) and NAME_RE.match(k) and isinstance(v, list) and v
    }


def left_behind(root: Path) -> dict[str, list[str]]:
    """What add-ons that are turned off here still have on this computer (a service entry): {add-on: [names]},
    as each said when it was turned off (ORCH-5502). An add-on that is off is never run, so `orch uninstall`
    cannot ask it; this note is how it still names what stays. One that is on again answers for itself."""
    on = active(root)
    return {k: v for k, v in _left_read(root).items() if k not in on}


def _look_left(root: Path, name: str, m: dict) -> list[str] | None:
    """`orch <name> leave --look --json`: the names of what its leave step would take away, nothing changed.
    None when it gave no answer (it does not know the question, or failed): not the same as nothing left."""
    r = _run_leave(root, name, m, "--look")
    if r is None or r[0] != 0:
        return None
    try:
        data = json.loads(r[1].strip().splitlines()[-1]) if r[1].strip() else {}
    except ValueError:
        return None
    left = data.get("left") if isinstance(data, dict) else None
    return [str(n) for n in left] if isinstance(left, list) else None


def _note_left(root: Path, name: str, left: list[str]) -> None:
    notes = _left_read(root)
    if left:
        notes[name] = left
    elif notes.pop(name, None) is None:
        return
    p = _left_path(root)
    if notes:
        p.parent.mkdir(parents=True, exist_ok=True)
        procs.write_text_atomic(p, json.dumps(notes, indent=2) + "\n")
    else:
        p.unlink(missing_ok=True)


def remove(root: Path, name: str, purge: bool = False) -> list[str]:
    """Turn the add-on off here. Returns the names of what it leaves on this computer (`leave` add-ons)."""
    if not NAME_RE.match(name):
        raise Refused(f"'{name}' is not an add-on name.")
    list_readable(root)
    a = listed(root)
    if name not in a:
        raise Refused(f"The {name} add-on is not turned on in this workspace.")
    _consents_to_change()  # before its process stops and its files go
    if purge:
        _purge_check(root, name)  # refuse before anything is changed
    m = discover().get(name) if consented(root, name) else None  # never run a package nobody turned on here
    # asked while it is still on: once it is off, nothing may run it, not even `orch uninstall` (ORCH-5502)
    asked = _look_left(root, name, m) if m is not None and m.get("leave") else None
    # no answer: what was noted before holds
    left = _left_read(root).get(name, []) if asked is None else asked
    if purge and left:
        raise Refused(
            f"The {name} add-on still has {', '.join(left)} on this computer, and --purge deletes what orch"
            f" needs to take that away. Turn it off without --purge: orch addon remove {name}"
        )
    if m is not None and m["background"]:
        env = addon_env(m, {**os.environ, "ORCH_ADDON": name, "ORCH_ROOT": str(root), "ORCH_BIN": orch_bin()})
        # its own "stopped" / "was not running" line is not for the person: the caller prints the summary
        r = subprocess.run(command(m, "stop"), cwd=root, env=env, stdout=subprocess.DEVNULL)
        if r.returncode != 0:
            print(f"Note: '{name} stop' did not finish cleanly; the process ends by itself.", file=sys.stderr)
    _remove_skill_folders(root, name)
    _set_gitignore(root, name, [])
    skills.remove_block(root, name, addon=True)
    del a[name]
    _save_active(root, a)
    drop_consent(root, name)
    _note_left(root, name, left)
    if purge:
        _purge(root, name)
    skillrender.refresh_skills(root)
    return left


_APP_NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")


def _shared_apps(root: Path, name: str) -> list[str]:
    """The publish apps a removed add-on left online for this workspace (Sheets: one per shared sheet, in
    .orch/addons/sheets/shares.json); only plain app names, never a key or a link."""
    try:
        with open(root / ".orch" / "addons" / name / "shares.json", "rb") as f:
            raw = f.read(1_000_001)
        data = json.loads(raw) if len(raw) <= 1_000_000 else None
    except (OSError, ValueError, RecursionError):  # a broken file must not stop the update
        return []
    entries = data.values() if isinstance(data, dict) else []
    apps = {e.get("app") for e in entries if isinstance(e, dict)}
    return sorted(a for a in apps if isinstance(a, str) and _APP_NAME_RE.fullmatch(a))


def _retire_removed(root: Path) -> list[str]:
    """Turn off, in this workspace, every add-on of REMOVED_ADDONS it still lists (ORCH-4130). Nothing of the
    person's is deleted: their files and the add-on's folder under .orch/addons stay (that folder may hold the
    keys of a shared link; orch keeps .orch/addons out of git). Lines for the person."""
    from orch import addonmoved

    a = listed(root)
    gone = [n for n in REMOVED_ADDONS if n in a and n not in discover()]
    lines: list[str] = []
    here = set(active(root)) if gone else set()  # turned on by this person on this computer
    for n in gone:
        _remove_skill_folders(root, n)
        skills.remove_block(root, n, addon=True)
        del a[n]
        drop_consent(root, n)
        lines += addonmoved.retired(root, n, here) or [
            f"The {n} add-on is no longer part of orch and was turned off here. Your files stay as they are."
        ]
        apps = _shared_apps(root, n)
        if apps:
            lines.append(
                "Links you shared with it still open until you stop them: "
                + "; ".join(f"orch publish delete {app}" for app in apps)
            )
    if gone:
        _save_active(root, a)
        skillrender.refresh_skills(root)
        skills.apply_agent_files(root)  # the instruction files no longer name it
    return lines


def _safe_addons_dir(root: Path) -> Path:
    """.orch and .orch/addons must be real folders inside the workspace (never links out)."""
    base = root.resolve()
    orch, ad = root / ".orch", root / ".orch" / "addons"
    for p in (orch, ad):
        if p.is_symlink() or skills._is_link(p):
            raise Refused(f"{p} is a link; orch will not delete anything through it.")
        if p.exists():
            try:
                p.resolve().relative_to(base)
            except ValueError:
                raise Refused(f"{p} points outside this workspace; orch will not delete there.") from None
    return ad


def _purge_check(root: Path, name: str) -> Path:
    """Everything that could make a purge unsafe, checked before anything is changed. Returns the folder."""
    ad = _safe_addons_dir(root)
    d = ad / name
    if d.is_symlink() or skills._is_link(d):
        raise Refused(f"{d} is a link; orch will not delete it or what it points to.")
    if d.is_dir():
        try:
            d.resolve().relative_to(ad.resolve())
        except ValueError:
            raise Refused(f"{d} points outside .orch/addons; orch will not delete it.") from None
        for p in d.rglob("*"):
            if p.is_symlink() or skills._is_link(p):
                try:
                    p.resolve().relative_to(d.resolve())
                except (ValueError, OSError):
                    raise Refused(f"{p} is a link that leaves the folder; orch will not delete it.") from None
    return d


def _purge(root: Path, name: str) -> None:
    d = _purge_check(root, name)
    if d.is_dir():
        shutil.rmtree(d)
    drop_config_table(root, name)


_HEADER_RE = re.compile(r"^\s*\[\[?\s*([^\]\[]+?)\s*\]\]?\s*(#.*)?$")


def drop_config_table(root: Path, name: str) -> None:
    """Remove the [<name>] table (and [<name>.*]) from .orch/config.toml; everything else stays."""
    p = root / ".orch" / "config.toml"
    if not p.is_file():
        return
    out, skipping = [], False
    for line in p.read_text(encoding="utf-8").splitlines(keepends=True):
        h = _HEADER_RE.match(line)
        if h:
            key = h.group(1).strip()
            skipping = key == name or key.startswith(name + ".")
        if not skipping:
            out.append(line)
    _write_atomic(p, "".join(out))


def _builtin_tier_here(name: str) -> bool:
    """The add-on on this computer's list is one of orch's own Built in ones, which can be turned off but not
    removed (ORCH-5452). Not one from a folder, a link or a workspace that has the same name, and not one orch
    no longer ships (ORCH-1369): those can be removed."""
    if tier_of(name).get("tier") != "built-in":
        return False
    e = next((e for e in registry(ships_check=False) if e["name"] == name), None)
    return e is not None and e["source"] == "built-in" and not _no_longer_ships(e)


def uninstall(root: Path, name: str) -> None:
    """Remove the package from this machine. Refused while it is on in this workspace."""
    if name in CORE_ADDONS or _builtin_tier_here(name):
        off = f"orch addon remove {name}"
        raise Refused(
            f"{name} is part of orch: you can turn it off, but not remove it. "
            + (
                f"Turn it off here with: {off}"
                if name in listed(root)
                else f"It is off here already; to turn it off in another workspace, run there: {off}"
            )
        )
    if name in active(root):
        raise Refused(f"The {name} add-on is turned on here. Turn it off first: orch addon remove {name}")
    if not installed_here(name):
        raise Refused(f"The add-on '{name}' is not installed.")
    own = next(
        (e for e in registry(ships_check=False) if e["name"] == name and e.get("own") is not None), None
    )
    if own is not None:  # made in a workspace: nothing of orch is reinstalled (ORCH-4321)
        from orch import addonown

        addonown.uninstall(root, name)
        return
    if _outside(name):  # its own environment: nothing of orch is reinstalled (ORCH-4320)
        from orch import addongit

        addongit.uninstall(root, name)
        return
    # every entry, also one this orch does not ship (any more): those must be removable too (ORCH-1369)
    rest = [e for e in _current_registry() if e["name"] != name]
    _reinstall(rest, save=True, then=[], root=root, done=f"{name} uninstalled")


def installed_here(name: str) -> bool:
    """On this computer's add-on list, also when this orch no longer ships it."""
    return name in [e["name"] for e in registry(ships_check=False)]


# ---------------------------------------------------------------- update


def _orch_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    from orch import __version__

    try:
        return version("orch-workspace")
    except PackageNotFoundError:
        return __version__


def _github_api() -> str | None:
    match = re.fullmatch(r"https://github\.com/([^/]+)/([^/]+)", repo().removesuffix(".git"))
    return f"https://api.github.com/repos/{match[1]}/{match[2]}" if match else None


def file_repo(r: str) -> Path | None:
    """A git source on this computer given as file:///path (a throwaway source for tests and trials): its
    folder, else None. Unlike a folder install, uv installs it at a ref, so it has commits and releases."""
    if not r.startswith("file://"):
        return None
    from urllib.parse import urlparse
    from urllib.request import url2pathname

    folder = Path(url2pathname(urlparse(r).path))
    if not folder.is_absolute():
        return None
    for f in (folder, folder.with_name(folder.name + ".git")):  # uv records a bare repo's URL without .git
        if f.is_dir():
            return f
    return None


def _source_sha() -> str | None:
    from urllib.parse import quote

    try:
        fr = file_repo(repo())
        if fr is not None:
            from orch import safegit

            rc, out, _ = safegit.run(
                ["rev-parse", "--verify", "-q", f"{ref()}^{{commit}}"],
                fr,
                5,
                read_only=True,
                filters=False,
                root=fr,
            )
            return _sha_or_none(out) if rc == 0 else None
        if _is_local(repo()):
            from orch import safegit

            rc, out, _ = safegit.run(  # the add-on source folder: same hardening as every git call
                ["rev-parse", "HEAD"], Path(repo()), 5, read_only=True, filters=False, root=Path(repo())
            )
            if rc != 0:
                return None
            return _sha_or_none(out)
        api = _github_api()
        if api:
            from orch import ghlook

            body = ghlook.open_api(
                f"{api}/commits/{quote(ref(), safe='')}",
                accept="application/vnd.github.sha",
                timeout=5,
                limit=200,
            )
            return _sha_or_none(body.decode("ascii", "replace"))
    except Exception:  # best effort: metadata must not prevent an update
        pass
    return None


ORCH_RELEASE_TAG_RE = re.compile(r"v?\d")


def _release_title() -> str | None:
    from orch.services import _printable

    try:
        api = _github_api()
        if api:
            from orch import ghlook

            release = ghlook.api_json(f"{api}/releases/latest", timeout=5)
            # The repo also releases the Companion, relay and publish (companion-v0.1.2 ...); GitHub's
            # "latest" can be one of those. Only orch's own version tag (v1.2.3 / 1.2.3) names this update.
            if not ORCH_RELEASE_TAG_RE.match(str(release.get("tag_name") or "")):
                return None
            title = release.get("name") or release.get("body")
            if isinstance(title, str) and title.strip():
                return _printable(title.strip().splitlines()[0])[:100] or None
    except Exception:  # best effort, including malformed release data
        pass
    return None


SHA_RE = re.compile(r"[0-9a-f]{40}")
SNAPSHOT_MAX_AGE = 600  # seconds: an older update-before.json belongs to an update that never finished


def _sha_or_none(v: object) -> str | None:
    """Only a full lowercase hex commit id counts: anything else (a proxy page, escape codes) is no sha."""
    v = v.strip() if isinstance(v, str) else v
    return v if isinstance(v, str) and SHA_RE.fullmatch(v) else None


def _write_atomic(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="\n")
        procs.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _stored_sha() -> str | None:
    try:
        d = json.loads((home() / "installed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _sha_or_none(d.get("sha")) if isinstance(d, dict) else None


def _save_installed(sha: str | None, release: int | str | None = None, pending: dict | None = None) -> None:
    """The commit this install came from and, when known, its release (what a person reads: 33 or "33.1").
    pending: no commit was known at install time; the ref and time it was installed from, so the commit and
    release are looked up later (updateinfo.resolve_pending)."""
    from orch import updateinfo

    data: dict = {"sha": _sha_or_none(sha)}
    if updateinfo.as_version(release) is not None:
        data["release"] = updateinfo.as_version(release)
    if data["sha"] is None and pending:
        data["pending"] = pending
    _write_atomic(home() / "installed.json", json.dumps(data))


def _pending_install(started: float) -> dict | None:
    """The ref and start time of an install whose commit GitHub did not tell (for a later lookup). The time
    from before the download: a release merged meanwhile then still shows as an update, never as installed."""
    try:
        return {"ref": ref(), "at": int(started)}
    except Refused:
        return None


def _stored_release() -> int | str | None:
    from orch import updateinfo

    return updateinfo.installed()["release"]


def _load_snapshot(root: Path, nonce: str | None) -> dict | None:
    """The snapshot of THIS update (same nonce, same workspace, fresh), else None. A snapshot that is
    broken or too old is deleted; one that belongs to another update is left alone."""
    import time

    path = home() / "update-before.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError):  # unreadable or not UTF-8: broken, delete it
        path.unlink(missing_ok=True)
        return None
    try:
        d = json.loads(raw)
        ok = (
            isinstance(d, dict)
            and isinstance(d.get("nonce"), str)
            and isinstance(d.get("root"), str)
            and isinstance(d.get("time"), (int, float))
            and math.isfinite(d["time"])
            and isinstance(d.get("orch"), str)
            and isinstance(d.get("addons"), dict)
            and all(isinstance(k, str) and isinstance(v, str) for k, v in d["addons"].items())
        )
    except ValueError:
        ok = False
    if not ok or time.time() - d["time"] > SNAPSHOT_MAX_AGE or d["time"] > time.time() + 60:
        path.unlink(missing_ok=True)
        return None
    if not nonce or d["nonce"] != nonce or d["root"] != str(root.resolve()):
        return None
    path.unlink(missing_ok=True)
    d["sha"] = _sha_or_none(d.get("sha"))
    from orch import updateinfo

    d["release"] = updateinfo.as_version(d.get("release"), stored=True)  # 33, or "33.1" for a fix release
    return d


NO_RELEASE_LOOKUP = (
    "orch was updated, but the release number could not be looked up (GitHub did not answer). "
    "It shows by itself once GitHub answers again."
)


UNKNOWN_VERSION = "0.0.0"  # the registry's version of a built-in add-on added before its manifest was read


def _update_lines(before: dict, found: dict, sha: str | None) -> tuple[list[str], bool]:
    """The lines to print and whether to restart. A restart needs a version change or a changed local
    source; a sha from the network only shows in the text."""
    from orch.services import _printable

    lines, restart, first = [], False, []
    old, new = _printable(before["orch"]), _printable(_orch_version())
    sha_changed = sha is not None and sha != before.get("sha")
    if old != new or sha_changed:
        line = f"Updating orch {old}" + (f" → {new}" if old != new else "")
        if sha:
            previous = f" {before['sha'][:8]}" if before.get("sha") else ""
            line += f" ({_printable(ref())}{previous} → {sha[:8]})"
        lines.append(line)
        restart = old != new or (_is_local(repo()) and sha_changed)
    for entry in registry():
        name = entry["name"]
        old = before["addons"].get(name)
        new = found.get(name, {}).get("version")
        if old is not None and isinstance(new, str) and old != new:
            # an add-on added without its manifest at hand is listed as UNKNOWN_VERSION until its first
            # update: that is no version it ever had, so no "0.0.0 → 0.2.0" line (ORCH-3653)
            if old == UNKNOWN_VERSION:
                first.append(f"{_printable(name)} {_printable(new)}")
            else:
                lines.append(f"Updating {_printable(name)} {_printable(old)} → {_printable(new)}")
            restart = True
    if first:
        lines.append("Updated add-ons: " + ", ".join(first))
    if sha is None:  # GitHub did not answer: the install ran, so it cannot be called up to date
        lines.append(NO_RELEASE_LOOKUP)
        restart = True
    if not lines:
        return ["orch is up to date."], False
    title = _release_title()
    if title:
        lines.append(title)
    return lines, restart


def _registered_workspaces(root: Path | None) -> set[Path]:
    """The workspaces the person set up on this machine: the one `orch update` runs in, and every workspace
    with a consent record (written when the person turned an add-on on there). Resolved paths. A consent
    record outlives an add-on turned off, so that folder stays registered: harmless, only live pids that the
    add-on itself verified are ever touched."""
    out: set[Path] = set()
    if root is not None:
        out.add(root.resolve())
    for rec in _consents():
        w = rec.get("workspace")
        if isinstance(w, str):
            out.add(Path(w).resolve())
    return out


def _malformed_running_entries() -> int:
    """Entries of running.json that are not usable (not an object, or workspace/addon/pid missing/wrong)."""
    from orch import services

    try:
        data = json.loads(services.running_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    if not isinstance(data, list):
        return 1
    return sum(
        not (
            isinstance(e, dict)
            and isinstance(e.get("workspace"), str)
            and isinstance(e.get("addon"), str)
            and isinstance(e.get("pid"), int)
        )
        for e in data
    )


RESTART_BY_HAND = "run orch stop, then orch start, in"  # `orch start` alone leaves a running add-on as it is


def _restart_updated(root: Path | None = None, only: set[str] | None = None, again: bool = True) -> list[str]:
    """Restart the services ORCH_HOME's running.json records, whoever runs the update and whatever its cwd or
    HOME: an update replaces the code of all of them. Only registered workspaces (see above): any other entry
    is listed, never touched. One lock around the whole thing. `only`: the add-ons whose code changed
    (_changed_addons); every other running service, in any workspace, is left as it is. A service another orch
    install started (services.install_id differs) is listed, never restarted from this one (ORCH-4116).
    `again`: what does not come up is started once more a moment after this command (ORCH-4727); the helper
    that does that (restartlater) says False, so it never starts another one."""
    from orch import services

    registered = _registered_workspaces(root)
    retired: list[str] = []
    for ws in sorted({e["workspace"] for e in services.running()}):
        if Path(ws).resolve() in registered:
            try:
                with services.locked():
                    retired += services._retire(Path(ws))
            except Exception:  # noqa: BLE001 - one workspace must not stop the update
                pass
    by_ws: dict[str, dict[str, int]] = {}
    recorded: dict[str, dict[str, dict]] = {}  # workspace -> add-on -> recorded launch environment
    skipped: list[str] = []
    bad = _malformed_running_entries()
    if bad:
        skipped.append(
            f"{bad} unreadable entr{'y' if bad == 1 else 'ies'} in the list of running services ignored"
        )
    from orch import normalprio

    for e in services.running():
        if not services.pid_alive(e.get("pid")):
            continue
        # ORCH-3615: one still in macOS's background band (started by an orch before ORCH-3569) is restarted
        # too, whatever changed: otherwise it stays at priority 4 until its own code changes
        if only is not None and e.get("addon") not in only and not normalprio.low(e.get("pid")):
            continue
        started_by = e.get("install")
        if services.foreign_install(started_by):
            # ORCH-4116: another orch install started it (the person's own one, seen from a test install):
            # restarting it from here would move it onto this build
            skipped.append(
                f"{e['addon']} ({Path(e['workspace']).name}) not restarted: the orch install in {started_by} "
                f"runs it, not this one; "
                f"{RESTART_BY_HAND} {e['workspace']}"
            )
            continue
        if Path(e["workspace"]).resolve() in registered:
            by_ws.setdefault(e["workspace"], {})[e["addon"]] = e["pid"]
            recorded.setdefault(e["workspace"], {})[e["addon"]] = e.get("env")
        else:
            skipped.append(
                f"{e['addon']} ({Path(e['workspace']).name}) not restarted; "
                f"{RESTART_BY_HAND} {e['workspace']}"
            )
    if not by_ws:
        return retired + skipped
    import signal

    # The caller may be one of the services we stop (e.g. the dashboard started this update): the terminal or
    # pipe goes away with it. Survive SIGHUP in this process only for the restart (services.start resets it
    # for what it spawns) and never let a dead output abort the work between stop and start.
    old_hup = None
    if hasattr(signal, "SIGHUP") and threading.current_thread() is threading.main_thread():
        old_hup = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    _output_failure_proof()
    done, bad = [], []
    try:
        with services.locked():  # one lock around every stop + start + check
            for ws in sorted(by_ws):
                try:
                    ok, lines = _restart_locked(services, Path(ws), by_ws[ws], recorded.get(ws, {}), again)
                except Exception as e:  # one workspace must not stop the others
                    why = services._printable(e)
                    ok, lines = (
                        [],
                        [
                            f"Restart {n} ({Path(ws).name}) to use the new version ({why})"
                            for n in sorted(by_ws[ws])
                        ],
                    )
                done += ok
                bad += lines
    except Exception as e:  # e.g. the lock timed out
        why = services._printable(e)
        return [
            f"Restart {n} ({Path(w).name}) to use the new version ({why})"
            for w in sorted(by_ws)
            for n in sorted(by_ws[w])
        ]
    finally:
        if old_hup is not None:
            signal.signal(signal.SIGHUP, old_hup)
    return retired + ([f"Restarted: {', '.join(done)}"] if done else []) + bad + skipped


def _output_failure_proof() -> None:
    """If stdout or stderr is already gone (broken pipe, closed terminal), point it at the null device so
    later prints cannot raise in the middle of a restart."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            try:
                with open(os.devnull, "w") as null:
                    os.dup2(null.fileno(), stream.fileno())
            except (OSError, ValueError, AttributeError):
                pass


def _say(text: str) -> None:
    try:
        print(text, flush=True)
    except (OSError, ValueError):  # the reader is gone: the update itself must not fail for it
        _output_failure_proof()


def _same_user(pid: int) -> bool:
    """The process belongs to this user (POSIX; Windows keeps the add-on's own checks)."""
    if os.name == "nt":
        return True
    try:
        r = subprocess.run(
            ["ps", "-o", "uid=", "-p", str(pid)], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return r.stdout.strip() == str(os.getuid())


def _unverified(services, root: Path, name: str, pid: int) -> str | None:
    """Why this recorded service can not be trusted, or None. The add-on's own `status` is the proof: it
    checks its record, the pid and its start time, the command line (this add-on's module for this folder) and
    the nonce challenge on its port, and names the pid. Also: same user, add-on active here."""
    if not isinstance(pid, int) or not services.pid_alive(pid) or not _same_user(pid):
        return "can't verify"
    try:
        m = services._services(root).get(name)
        if m is None:
            return "can't verify"
        res = services._call(root, name, m, "status")
    except Exception:  # noqa: BLE001 - a forged folder must not break the update
        return "can't verify"
    if res.get("running") is not True or res.get("busy") is True or res.get("pid") != pid:
        return "can't verify"
    return None


def _is_up(services, root: Path, name: str, old_pid: int | None) -> bool:
    """Running again under a NEW pid (the old process is gone)."""
    return any(
        e.get("addon") == name
        and e["workspace"] == str(root)
        and e.get("pid") != old_pid
        and services.pid_alive(e.get("pid"))
        for e in services.running()
    )


def _restart_locked(
    services,
    root: Path,
    olds: dict[str, int],
    recorded: dict[str, dict] | None = None,
    again: bool = True,
) -> tuple[list[str], list[str]]:
    """Restart these add-ons of one workspace. Returns (labels restarted, lines for what went wrong)."""
    label = lambda n: f"{n} ({root.name})"  # noqa: E731
    if not (root / ".orch").is_dir():
        return [], [
            f"Restart {label(n)} to use the new version (workspace folder is gone)" for n in sorted(olds)
        ]
    # running.json is only a hint (anything under ORCH_HOME may write it): act on a service only after the
    # add-on itself verified it live, and never start a workspace whose service was not verified.
    lines, names = [], set()
    for n in sorted(olds):
        why = _unverified(services, root, n, olds[n])
        if why:
            lines.append(f"{label(n)} not restarted ({why}); {RESTART_BY_HAND} {root}")
        else:
            names.add(n)
    if not names:
        return [], lines
    from orch import settingsfile

    bad = settingsfile.problem(root)
    if bad:  # the start would refuse: the running ones stay up (ORCH-5110)
        why = f"{bad['text']} {bad['fix']} Then {RESTART_BY_HAND} {root}"
        return [], [*lines, *(f"{label(n)} not restarted: {why}" for n in sorted(names))]
    try:
        stops = {r["addon"]: r for r in services.stop(root, only=names, restart=True)}
    except Exception as e:
        why = services._printable(e)
        return [], [f"Restart {label(n)} to use the new version (stop failed: {why})" for n in sorted(names)]
    stopped = {n for n in names if stops.get(n, {}).get("stopped")}
    for n in sorted(names - stopped):
        why = services._printable(stops.get(n, {}).get("error") or "did not stop")
        lines.append(f"Restart {label(n)} to use the new version (stop failed: {why})")
    # The environment: this terminal's, plus ORCH_HOME and (not in a test install) HOME from the system (see
    # launchenv). Nothing the service recorded is replayed (that file is writable by any process of this
    # user); it is only compared.
    from orch import launchenv

    over, env_notes = launchenv.overrides(home())
    used = launchenv.apply(dict(os.environ), over)
    envs = {n: over for n in names}
    for note in env_notes:  # once for the workspace, not per service
        lines.append(f"{root.name}: {note}")
    for n in sorted(names):
        diff = launchenv.differs((recorded or {}).get(n), used)
        if diff:
            lines.append(
                f"{label(n)} started with a different {'/'.join(diff)}; restarted with "
                f"{launchenv.home_said(over, used)} and this terminal's PATH "
                f"(run orch stop, then orch start, in {root} if that is wrong)"
            )
    errors: dict[str, str] = {}
    todo = set(stopped)
    for _attempt in range(2):  # one retry for what did not come up
        if not todo:
            break
        try:
            rows = services.start(root, only=set(todo), envs={n: envs[n] for n in todo})
        except Exception as e:
            for n in todo:
                errors.setdefault(n, services._printable(e))
            continue
        by = {r["addon"]: r for r in rows}
        for n in list(todo):
            if by.get(n, {}).get("running") and _is_up(services, root, n, olds[n]):
                lines += [f"{label(n)}: {x}" for x in services.problem_lines(by[n])]
                todo.discard(n)
                errors.pop(n, None)
            elif by.get(n, {}).get("error"):
                errors.setdefault(n, services._printable(by[n]["error"]))
    for n in sorted(todo):
        lines.append(
            f"{label(n)} stopped, start it with: orch start" + (f" ({errors[n]})" if n in errors else "")
        )
    if (
        todo and again
    ):  # ORCH-4727: once more when this command has ended (a busy computer, a port still held)
        _restart_later(root, sorted(todo), only=set())
    return [label(n) for n in sorted(stopped - todo)], lines


def _refresh_project(root: Path, quiet: bool = False) -> tuple[list[str], list[str], dict]:
    """Put the installed orch's skills and AGENTS blocks into this workspace: orch's own and those of every
    add-on that is on here. Returns (what was refreshed, the add-ons that are on, the add-ons found).
    `quiet`: no line about an add-on that changed on disk (another workspace than the one being worked in)."""
    done = []
    if (root / ".orch" / "harness" / "skills" / "orch").is_dir():
        from orch.init import init

        init(root)
        done.append("orch")
    found = discover()
    a = listed(root)
    on = sorted(active(root))
    for n in sorted(set(a) - set(on)):
        if _stale_consent(root, n) and not quiet:
            print(
                f"Add-on {n} changed on disk since you turned it on, so it was not refreshed. "
                f"Check it, then turn it on again: orch addon add <folder> --yes",
                file=sys.stderr,
            )
    for n in on:
        m = found.get(n)
        if m is None:
            continue
        _apply_project(root, m)
        a[n]["version"] = m["version"]
        done.append(f"orch-{n}")
    if a:
        _save_active(root, a)
    return done, on, found


def _refresh_other_workspaces(root: Path) -> list[str]:
    """ORCH-5317: one update replaces the code of every workspace on this computer (_restart_updated restarts
    their services), so the skills of the other registered workspaces are refreshed with it; otherwise their
    helpers work with the new code by the old instructions. Only a folder that still is an orch workspace
    with the orch skill in place. Returns one line per workspace that could not be refreshed; one workspace
    never stops the update or the others."""
    here = root.resolve()
    lines = []
    for ws in sorted(_registered_workspaces(None) - {here}):
        if not (ws / ".orch" / "harness" / "skills" / "orch").is_dir() or not _orch_dir_is_plain(ws):
            continue
        try:
            _refresh_project(ws, quiet=True)
        except Exception as e:  # noqa: BLE001 - see the docstring
            from orch import services

            lines.append(
                f"The orch skills in {ws.name} are still the old ones ({services._printable(e)}). "
                f"Run orch update in {ws}"
            )
    return lines


def update(
    root: Path,
    project_only: bool = False,
    after_install: bool = False,
    *,
    json_output: bool = False,
    report: list[str] | None = None,
    nonce: str | None = None,
    notes: list[str] | None = None,
) -> list[str]:
    """Reinstall orch + every installed add-on together, then refresh this project's skills and blocks.
    after_install: the install script just put a bare orch in place; put the registered add-ons back."""
    if after_install:
        from orch import updateinfo

        sha_now = _source_sha() or _sha_or_none(updateinfo.origin_sha())  # no network: what uv recorded
        import time

        _save_installed(
            sha_now,
            updateinfo.release_now(sha_now),
            None if sha_now else _pending_install(time.time() - 600),  # looked up later (ORCH-1399)
        )
        reg = _current_registry()
        if reg:
            names = ", ".join(e["name"] for e in reg)
            done = f"add-ons installed again: {names}"
            if _reinstall(reg, save=True, then=[], root=root, done=done, swapped=True):
                print("Add-ons installed again: " + names)
        elif lines := _restart_updated(root):  # no add-on to put back; a part of orch itself may run
            _say("\n".join(lines))
        return []
    if not project_only:
        import time

        from orch import updatenotes

        nonce = secrets.token_hex(16)
        snapshot = {
            "nonce": nonce,
            "root": str(root.resolve()),
            "time": time.time(),
            "orch": _orch_version(),
            "addons": {e["name"]: e["version"] for e in registry()},
            "sha": _stored_sha(),
            "release": _stored_release(),
            "notes": updatenotes.ids(),
        }
        before_path = home() / "update-before.json"
        _write_atomic(before_path, json.dumps(snapshot))
        try:
            _reinstall(
                _current_registry(),
                save=False,
                then=[
                    [
                        "update",
                        "--project-only",
                        "--update-nonce",
                        nonce,
                        *(["--json"] if json_output else []),
                    ]
                ],
                root=root,
                done="orch updated",
                restart=False,  # the project step restarts what runs (with the update's own text)
            )
        except BaseException:
            before_path.unlink(missing_ok=True)  # a failed install leaves no stale snapshot
            raise
        return []
    # The NEW code runs from here on. An older orch did the install step with its own catalog and still kept
    # add-ons this version no longer ships (dashboard-tester, installed then from its placeholder package):
    # take them off the list now, one plain line each (ORCH-1369).
    _current_registry()
    gone_lines = _retire_removed(root)
    if gone_lines and not json_output:
        _say("\n".join(gone_lines))
    if notes is not None:
        notes.extend(gone_lines)
    before = _load_snapshot(root, nonce)
    done, on, found = _refresh_project(root)
    # ORCH-5317: the new code runs in every workspace of this orch home, so their skills follow it too
    other_lines = _refresh_other_workspaces(root)
    if other_lines and not json_output:
        _say("\n".join(other_lines))
    if notes is not None:
        notes.extend(other_lines)
    setup_lines = run_setup(root, [n for n in on if n in found])
    if setup_lines and not json_output:
        _say("\n".join(setup_lines))
    if notes is not None:
        notes.extend(setup_lines)
    sha = _source_sha()
    if before is not None:
        lines, _changed = _update_lines(before, found, sha)
        from orch import updateinfo, updatenotes

        new_release, more = updateinfo.after_update(before.get("sha"), before.get("release"), sha, root)
        lines += more  # "Updated orch 15 → 16", then what changed
        if arrived := updatenotes.arrived(before.get("notes")):
            lines += [updatenotes.HEADING, *[f"  - {t}" for t in arrived]]
        if not json_output:
            _say("\n".join(lines))
        restart_lines = _restart_updated(root)  # whatever changed: what runs is the old install
        if restart_lines and not json_output:
            _say("\n".join(restart_lines))
        if report is not None:
            report.extend(lines)
        if notes is not None:
            notes.extend(restart_lines)  # for --json: restarted, skipped and failed services
        from orch import selfcheck

        check_lines = selfcheck.after_update(root, before.get("release"), new_release)
        if check_lines and not json_output:
            _say("\n".join(check_lines))
        if notes is not None:
            notes.extend(check_lines)
        reg = registry()
        for entry in reg:
            if entry["name"] in found:
                entry["version"] = found[entry["name"]]["version"]
        _save_registry(reg)
        # No commit answer: drop the old number so it is not shown for the new code; remember what was
        # installed so the commit and release are looked up once GitHub answers again.
        _save_installed(sha, new_release, None if sha else _pending_install(before["time"]))
    return done
