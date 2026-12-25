"""The orch harness lives under .orch/harness/ and stays local: orch never edits a file the team owns.

    .orch/harness/blocks/<name>.md       text of the core block and of each add-on block
    .orch/harness/AGENTS.orch.md         all blocks joined (what an agent reads)
    .orch/harness/skills/<skill>/        the real skill folders (orch, orch-<add-on>)
The places agents look are links (or, where links are not allowed, copies) to those skill folders, plus a local
local instruction file (named in agents.json); all of them are listed in .git/info/exclude, so `git status` stays clean.
"Share with team" is the one opt-in that writes into team files (AGENTS.md and .gitattributes)."""
# ruff: noqa: E501

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

from orch import procs
from orch.errors import Refused

HARNESS = Path(".orch") / "harness"
COPY_HARNESS = ".orch-harness"  # in a separate copy: its own AGENTS.orch.md, refreshed at each start
COPY_MARK = ".orch-copy"  # inside a copy made where links are not allowed: "orch owns this folder"
COPY_PART = ".orch-copy.part"  # the file being copied; moved into place only once it is whole (ORCH-2011)
LOCAL_MARK = ("<!-- orch:begin local -->", "<!-- orch:end local -->")
EXCLUDE_MARK = ("# orch:begin", "# orch:end")
SHARE_MARK = ("<!-- orch:begin share -->", "<!-- orch:end share -->")
SHARE_TEXT = (
    "## orch\n"
    "If the `orch` command exists on your computer, read `.agents/skills/orch/SKILL.md` before you work on tickets.\n"
    "If it does not, ignore this section."
)
ATTR_LINE = "AGENTS.md merge=union"
ATTR_COMMENT = "# orch: same text for everyone, so merges keep both sides"
CORE_LOCAL = "orch*"


def harness_dir(root: Path) -> Path:
    return root / HARNESS


def _inside(root: Path, p: Path) -> bool:
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def is_link(p: Path) -> bool:
    if p.is_symlink():
        return True
    if sys.platform == "win32":
        try:
            return bool(os.lstat(p).st_file_attributes & 0x400)
        except (OSError, AttributeError):
            return False
    return False


def check_harness(root: Path, dest: Path | None = None) -> None:
    """.orch, .orch/harness, its subfolders and dest must be real folders inside the project."""
    h = harness_dir(root)
    between = []
    if dest is not None:
        d = Path(os.path.abspath(dest))
        between = [*(q for q in d.parents if h.absolute() in q.parents)]
        if d.is_dir() or not is_link(d):  # a link to a file is replaced by the writer, never followed
            between.append(d)
    for p in (root / ".orch", h, h / "skills", h / "blocks", *between):
        if is_link(p):
            raise Refused(f"{p} is a link; orch will not write there. Make it a plain folder and try again.")
        if p.exists() and not _inside(root, p):
            raise Refused(f"{p} points outside this project; orch will not write there.")


# ------------------------------------------------------------------ plain files


def write_text(path: Path, text: str, mode: int = 0o644, replace_link: bool = False) -> None:
    """Atomic write; never through a link at the destination (a link to a file is refused, or with
    replace_link replaced by the new file, the target untouched)."""
    if is_link(path) and not replace_link:
        raise Refused(f"{path} is a link; orch will not write through it.")
    if path.exists() and not path.is_file():
        raise Refused(f"{path} is not a regular file; orch will not write there.")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():  # a file that exists keeps its permissions and its line endings
        mode = path.stat().st_mode & 0o7777
        try:
            if b"\r\n" in path.read_bytes():
                text = text.replace("\r\n", "\n").replace("\n", "\r\n")
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        os.chmod(tmp, mode)
        procs.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read(path: Path) -> str:
    if is_link(path):
        raise Refused(f"{path} is a link; orch will not read or write through it.")
    return path.read_bytes().decode("utf-8").replace("\r\n", "\n") if path.is_file() else ""


# ------------------------------------------------------------------ blocks -> AGENTS.orch.md


def block_file(root: Path, name: str, addon: bool) -> Path:
    return harness_dir(root) / "blocks" / (f"addon-{name}.md" if addon else f"{name}.md")


def strip_comments(body: str) -> str:
    """No HTML comment (and no piece of one) stays in a block; pieces cannot join into a marker."""
    while True:
        new = re.sub(r"<!--.*?-->", "", body, flags=re.S)
        if new == body:
            return body.replace("<!--", "").replace("-->", "")
        body = new


def set_block(root: Path, name: str, body: str, addon: bool = False) -> None:
    check_harness(root)
    body = strip_comments(body).strip()
    write_text(block_file(root, name, addon), body + "\n")
    rebuild(root)


def remove_block(root: Path, name: str, addon: bool = False) -> None:
    check_harness(root)
    block_file(root, name, addon).unlink(missing_ok=True)
    rebuild(root)


def current_block(root: Path, name: str, addon: bool = True) -> str | None:
    p = block_file(root, name, addon)
    return p.read_text(encoding="utf-8") if p.is_file() and not is_link(p) else None


def combined(root: Path) -> str:
    d = harness_dir(root) / "blocks"
    if not d.is_dir():
        return ""
    files = sorted(p for p in d.glob("*.md") if p.is_file() and not is_link(p))
    files.sort(key=lambda p: (p.name.startswith("addon-"), p.name))  # core first, then add-ons by name
    from orch import workrules

    rules = workrules.text(root) if files else ""  # ORCH-4724: first, they win over orch's general rules
    parts = [rules] if rules else []
    for p in files:
        if _skill_hidden(root, p.name):
            continue  # a retired skill (or one not for this system) is not offered: its block goes too
        text = p.read_text(encoding="utf-8").rstrip("\n") + "\n"
        if p.name.startswith("addon-"):
            text += _addon_extra(root, p.name[len("addon-") : -len(".md")])
        parts.append(text)
    return "\n".join(parts)


def _skill_hidden(root: Path, block_name: str) -> bool:
    """The skill a block file belongs to (<name>.md -> skills/<name>, addon-<n>.md -> skills/orch-<n>) is hidden."""
    from orch import skillstatus

    stem = block_name[: -len(".md")]
    skill = f"orch-{stem[len('addon-') :]}" if stem.startswith("addon-") else stem
    d = harness_dir(root) / "skills" / skill
    if not safe_skill_name(skill) or is_link(d) or not (d / "SKILL.md").is_file():
        return False
    return skillstatus.hidden_reason(d) is not None


EXTRA_CAP = 3072  # bytes of live text one add-on may add under its block


def _addon_extra(root: Path, name: str) -> str:
    """Live text of an active add-on (.orch/addons/<name>/AGENTS-extra.md), data written between starts: a link or a
    non-file is ignored, HTML comments are stripped, at most EXTRA_CAP bytes, cut at the last whole line."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
        return ""
    d = root / ".orch" / "addons" / name
    f = d / "AGENTS-extra.md"
    try:
        if is_link(d) or is_link(f) or not f.is_file():
            return ""
        raw = f.read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")
    except OSError:
        return ""
    text = strip_comments(raw).strip("\n")
    kept, used = [], 0
    for line in text.split("\n"):
        n = len(line.encode("utf-8")) + 1
        if used + n > EXTRA_CAP:
            break
        kept.append(line)
        used += n
    return "\n".join(kept).strip("\n") + "\n" if any(x.strip() for x in kept) else ""


def rebuild(root: Path) -> None:
    text = combined(root)
    out = harness_dir(root) / "AGENTS.orch.md"
    if text:
        write_text(out, text)
    else:
        out.unlink(missing_ok=True)


def start_text(root: Path) -> str:
    """The orch block for the start prompt of a run by an agent that does not read the local file."""
    return combined(root).strip()


# ------------------------------------------------------------------ git exclude


def _git_exclude(root: Path) -> tuple[Path, str] | None:
    """(.git/info/exclude, path of the project below the git top folder) or None when this is no git repo."""
    sg = _safegit()
    if not sg.have_git(root):
        if sg.git_on_path():
            print("orch: git excludes skipped: no git that orch trusts was found.", file=sys.stderr)
        return None
    rc, raw, _ = _rev_parse(sg, root, ("rev-parse", "--show-toplevel", "--git-path", "info/exclude"))
    if rc != 0:
        return None
    out = raw.decode("utf-8", "surrogateescape").splitlines()
    if len(out) != 2:
        return None
    top, ex = Path(out[0]), Path(out[1])
    if not ex.is_absolute():
        ex = root / ex
    try:
        rel = root.resolve().relative_to(top.resolve()).as_posix()
    except ValueError:
        return None
    return ex, ("" if rel == "." else rel)


def exclude_set(root: Path, tag: str, lines: list[str]) -> bool:
    """Own block `tag` of .git/info/exclude (no lines = block removed). True when the file is in place;
    False when this is no git repo (nothing to exclude from)."""
    found = _git_exclude(root)
    if found is None:
        return False
    ex, rel = found
    if is_link(ex):
        raise Refused(f"{ex} is a link; orch will not write there.")
    b, e = f"{EXCLUDE_MARK[0]} {tag}", f"{EXCLUDE_MARK[1]} {tag}"
    rows = (ex.read_text(encoding="utf-8") if ex.is_file() else "").splitlines()
    if b in rows and e in rows[rows.index(b) :]:
        i = rows.index(b)
        rows = rows[:i] + rows[rows.index(e, i) + 1 :]
    if lines:
        esc = re.sub(r"([\\\[\]*?])", r"\\\1", rel)  # a folder name with glob characters stays literal
        prefix = "/" + (esc + "/" if esc else "")
        rows += [b, *[prefix + ln.lstrip("/") for ln in lines], e]
    new = "\n".join(rows) + "\n" if rows else ""
    if new != (ex.read_text(encoding="utf-8") if ex.is_file() else ""):
        write_text(ex, new)
    return True


# Local paths relative to .orch/: orch's own .gitignore keeps them out of git with or without git info
# exclude, written before anything else and independent of linking. It lists itself.
# The contract list (contracts/local-files.md, "Local-only lines"): ONE constant, and a test parses the contract
# and checks it is the same, so the two cannot drift.
CONTRACT_IGNORE = [
    ".gitignore",
    ".local-id",
    "secrets/",
    "inbox/",
    "inbox-seen.json",
    "inbox-notes.json",
    "outbox/",
    "addons/",
    "run/",
    "harness/",
    "tickets/*/evidence/",
    "record/",
    "diag/",
    ".usage-salt",
]
ORCH_IGNORE = [
    *CONTRACT_IGNORE,
    "tmp-refresh/",
    "local/",
    "chat/",
    "tickets/.lock-*",  # per-ticket write locks
    "cache/",  # add-on caches (ORCH-1873): stay ignored after `orch addon remove` without --purge
    # Personal by default (9 Nov): tickets (history, phone texts, artifacts, the Chat ticket), the counter and the
    # per-person settings stay out of a team repo. Fixed patterns only, never derived from data.
    "tickets/",
    "ticket-counter.json",
    "config.toml",
    "addons.json",
    # the reference template `orch init` writes (#1867): orch's own file, rewritten when missing; the checks a
    # workspace adds next to it stay visible to git
    "checks/_template.json",
    "workspace-rules.md",  # ORCH-4724: names of people and accounts; personal like the tickets
    # which messages the relay took (ORCH-2313): it was missing here, so in a git repository every write of
    # it was refused without a word and a message another command had sent kept showing as not sent
    "relay-posted.json",
    # goals, to-dos and their files, and who changed which rule (ORCH-5384): the person's, as the tickets are
    "spaces/",
    "rule-changes.jsonl",
]


_GENERAL_SEEN: dict[str, tuple[int, float, list[str]]] = {}  # root -> (folder change time, looked at, lines)
GENERAL_KEEP = 10.0  # seconds an answer of _general_lines_now is kept while the tickets folder is unchanged


def _general_lines(root: Path) -> list[str]:
    """_general_lines_now, kept for at most GENERAL_KEEP seconds while the tickets folder is unchanged
    (ORCH-1622: one pull makes hundreds of private writes). orch saves a ticket by renaming a new file into
    place, which changes the folder's time; the short limit covers a file edited in place by hand."""
    try:
        stamp = (root / ".orch" / "tickets").stat().st_mtime_ns
    except OSError:
        return _general_lines_now(root)
    key, now = str(root), time.monotonic()
    seen = _GENERAL_SEEN.get(key)
    if seen and seen[0] == stamp and 0 <= now - seen[1] < GENERAL_KEEP:
        return list(seen[2])
    out = _general_lines_now(root)
    _GENERAL_SEEN[key] = (stamp, now, out)
    return list(out)


def _general_lines_now(root: Path) -> list[str]:
    """The hidden General (Chat) ticket keeps the person's private Chat history: its file is local too.
    Its id is random, so the line is the exact file name. Only a safe file STEM is ever written (never the
    JSON's own id field, which an agent could fill with newlines or globs), and a file git already tracks
    is left alone (the team owns it)."""
    import re

    from orch import tickets

    out: list[str] = []
    try:
        d = root / ".orch" / "tickets"
        try:  # the index says which tickets are hidden; only the files it has no row for are read (ORCH-1622)
            from orch import ticketindex

            hidden, unknown = ticketindex.hidden_or_unknown(root)
            files = [d / f"{tid}.json" for tid in sorted({*hidden, *unknown})]
        except Exception:  # noqa: BLE001 - no index: every file, as before
            files = sorted(d.glob("t_*.json"))
        tracked: set[str] | None = None
        listed = (
            False  # the tracked tickets are listed once, on the first hidden one (not a git run per file)
        )
        for f in files:
            stem = f.stem
            if f.is_symlink() or not re.fullmatch(r"t_[a-z0-9]{6,16}", stem):
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or data.get("id") != stem:
                continue
            if not tickets.is_hidden(data):  # Chat, Manager, sessions without a ticket: this computer's own
                continue
            if not listed:
                tracked, listed = tracked_ticket_paths(root), True
            if tracked is None or f".orch/tickets/{f.name}".casefold() in tracked:
                continue  # already committed by the team (or git cannot say): ignoring it would change nothing
            out.append(f"tickets/{stem}.json")
    except OSError:
        return []
    return out


def _tracked(root: Path, rel: str) -> bool:
    try:
        if not _in_git_repo(root):
            return False  # plain folder (or no git program there): nothing can be tracked
    except Refused:
        return True  # cannot tell: treat the file as the team's
    listed = _orch_listed(root, rel)  # ORCH-2384: the one listing of this command, when it can answer
    if listed is not None:
        return listed
    # .ORCH/... tracked is this file too (icase)
    rc, _, _ = _safegit().run_bytes(["ls-files", "--error-unmatch", "--", f":(icase){rel}"], root, 10)
    if rc not in (0, 1):  # 0 = tracked, 1 = not tracked; anything else (123, no git, a crash) = cannot tell
        return True  # ... and that means "the team's file": the safe direction
    return rc == 0


def tracked_ticket_paths(root: Path) -> set[str] | None:
    """List ticket paths once from the outer repo; None means ownership cannot be established."""
    try:
        if not _in_git_repo(root):
            return set()
    except Refused:
        return None
    if (
        _index_key(root) is not None
    ):  # ORCH-2384: the one listing of this command (every tracked file under .orch)
        names = _orch_tracked(root)
        return (
            None if names is None else {n.casefold() for n in names[0]}
        )  # a failed listing is not tried twice
    rc, raw, _ = _safegit().run_bytes(["ls-files", "-z", "--", ":(icase,literal).orch/tickets"], root, 10)
    if rc != 0:
        return None
    return {os.fsdecode(n).casefold() for n in raw.split(b"\0") if n}


def _refusal_text(root: Path, default: str) -> str:
    """What the person reads when git is not asked: the plain reason when the root is their home folder or a
    drive root (safegit.unusable_root), else `default`."""
    from orch import safegit

    why = safegit.unusable_root(root)
    return f"{why[0].upper()}{why[1:]}. Nothing was stored." if why else default


# What "closed" means when orch finds no git it trusts (no trusted git: safegit.have_git is False), per caller:
#   _in_git_repo / check_private_path / _ignored -> refuse (nothing private is stored);
#   _tracked -> "tracked" (the team's file: not touched); _git_exclude -> skipped with a note;
#   filesig.files_sig -> None (no signature).
def _safegit():
    """The safegit module (imported late: safegit needs addons, addons needs this module)."""
    from orch import safegit

    return safegit


is_tracked = _tracked  # public: other modules ask whether git tracks a file


_REV_PARSE: dict = {}  # folder -> (state key, answer): git is asked again whenever the key changes
_REV_PARSE_MAX = 256


def _git_state_key(root: Path):
    """What decides git's answer to "is this inside a work tree", read with plain stats (no process): for the
    PHYSICAL folder (links resolved, as git sees it) and every parent, the .git entry (a real folder only) with
    its config and HEAD, and the HEAD and objects entries of a bare repository. None = cannot tell cheaply (a
    .git file or link, an odd entry, a GIT_ variable): then git is asked every time."""
    key = [tuple(sorted((k, v) for k, v in os.environ.items() if k.startswith("GIT_")))]
    try:
        base = Path(os.path.realpath(root))
        for d in (base, *base.parents):
            for bare in ("HEAD", "objects"):  # a bare repository made in place has no .git entry
                try:
                    key.append(os.lstat(d / bare).st_ino)
                except FileNotFoundError:
                    key.append(None)
            try:
                st = os.lstat(d / ".git")
            except FileNotFoundError:
                key.append(None)
                continue
            if not os.path.isdir(d / ".git") or os.path.islink(d / ".git"):
                return None
            parts = [st.st_ino, st.st_mode]
            for name in ("config", "HEAD"):
                try:
                    f = os.lstat(d / ".git" / name)
                    parts += [f.st_ino, f.st_mtime_ns, f.st_size]
                except FileNotFoundError:
                    parts.append(None)
            key.append((str(d), *parts))
    except OSError:
        return None
    return (str(base), *key)


def _rev_parse(sg, root: Path, argv=("rev-parse", "--is-inside-work-tree")):
    """A git rev-parse question about this folder. A definite answer (success, or "not a git repository") is
    kept while the stat key of the repository files is unchanged: a new `git init`, a removed .git or a changed
    config (core.bare) asks git again. A timeout, a refusal or any other failure is never kept."""
    key = _git_state_key(root)
    name = (os.path.realpath(root), argv)
    if key is not None:
        hit = _REV_PARSE.get(name)
        if hit and hit[0] == key:
            return hit[1]
    got = sg.run_bytes(list(argv), root, 10)
    rc, _, err = got
    definite = rc == 0 or (rc not in (124, 125, 126, 127) and "not a git repository" in err.lower())
    if key is not None and definite:
        if len(_REV_PARSE) >= _REV_PARSE_MAX:
            _REV_PARSE.clear()
        _REV_PARSE[name] = (key, got)
    return got


def _in_git_repo(root: Path) -> bool:
    """True inside a git work tree, False when there is none. Any other git failure (dubious ownership, a broken
    index, ...) refuses: an unknown state is never treated as "no repo"."""
    sg = _safegit()
    rc, out, err = 127, b"", ""
    why = sg.unusable_root(root)
    if why:
        raise Refused(f"{why[0].upper()}{why[1:]}. Nothing was stored.")
    if not sg.have_git(root):
        if sg.git_on_path():  # a git exists but none is trusted (a planted one?): never "not a repo"
            raise Refused(
                "orch found no git it trusts here, so it cannot tell what is ignored. Nothing was stored."
            )
    else:
        rc, out, err = _rev_parse(sg, root)
    if rc == 127:
        # no git program: fine in a plain folder, but a folder that has .git cannot be checked, so refuse
        for d in (root.absolute(), *root.absolute().parents):
            if os.path.lexists(d / ".git"):
                raise Refused(
                    "git is not installed, so orch cannot tell what is ignored here. Nothing was stored."
                ) from None
        return False
    if rc == 0:
        if out.strip() == b"true":
            return True
        # git says "not a work tree" although a .git is here (e.g. core.bare=true, which an agent can set in the
        # repo config): never "no repo", or the files it tracks would be hidden from Move and sync
        for d in (root.absolute(), *root.absolute().parents):
            if os.path.lexists(d / ".git"):
                raise Refused(
                    "git says this folder is not a working copy although it has a git repository (check the "
                    "repository settings, e.g. core.bare). Nothing was stored."
                )
        return False
    if rc not in (124, 125, 126) and "not a git repository" in err.lower():
        return False
    if rc in (124, 125, 126):
        raise Refused("orch cannot ask git about this folder. Nothing was stored.")
    raise Refused("git cannot be read in this folder (is it owned by someone else?). Nothing was stored.")


def _ignored(root: Path, rel: str) -> bool:
    rc, _, _ = _safegit().run_bytes(["check-ignore", "-q", "--", rel], root, 10)
    if rc == 0:
        return True
    if rc == 1:
        return False
    if rc in (124, 125, 126, 127):
        raise Refused(_refusal_text(root, "orch cannot ask git about this folder. Nothing was stored."))
    raise Refused("git could not say whether private files are ignored here. Nothing was stored.")


def _untracked_all(root: Path, rels: list[str]) -> bool:
    """One git process for several paths: True only when the index definitely holds none of them (an empty
    listing). False means "ask path by path" (something is tracked, or git failed)."""
    answers = [_orch_listed(root, r) for r in rels]  # ORCH-2384: no process when the kept listing can answer
    if None not in answers:
        return not any(answers)
    rc, out, _ = _safegit().run_bytes(["ls-files", "-z", "--", *[f":(icase){r}" for r in rels]], root, 10)
    return rc == 0 and not out.strip(b"\0")


def _ignored_all(root: Path, rels: list[str]) -> bool:
    """One git process for several paths: True only when git names every one of them as ignored. False means
    "ask path by path" (at least one is not ignored, or git failed), so the answers and refusals stay the same."""
    rels = list(dict.fromkeys(rels))
    rc, out, _ = _safegit().run_bytes(["check-ignore", "--", *rels], root, 10)
    return rc == 0 and len([ln for ln in out.splitlines() if ln.strip()]) == len(rels)


PROBES = (".orch/secrets/probe", ".orch/run/probe", ".orch/outbox/probe")

# ORCH-2313: one `orch relay send` or `inbox` writes the same few private files several times, and every write
# asked git twice (one relay send: 10 git processes, 4-12 s on a busy computer). Git's "not tracked and ignored"
# for one file is kept for a moment while every file that decides it is unchanged. Only that full yes is kept;
# anything else asks git again and refuses as before.
_PRIVATE_SEEN: dict[tuple[str, str], tuple[tuple, float]] = {}  # (folder, file) -> (stat key, looked at)
PRIVATE_KEEP = 10.0  # seconds
_PRIVATE_MAX = 512


def _global_ignore_inputs(top: Path) -> list[Path] | None:
    """Stat the default global ignore file; ask git each time for configured paths or includes.

    Resolving arbitrary git config includes here would duplicate git's parser. A bounded read of the
    known config files can only disable the short memo; git remains the source of the actual answer.
    """
    home = Path.home()
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    configs = [top / ".git" / "config", home / ".gitconfig", xdg / "git/config"]
    configs += [Path(os.environ[k]) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM") if os.environ.get(k)]
    configs += [
        Path(p) for p in ("/etc/gitconfig", "/usr/local/etc/gitconfig", "/opt/homebrew/etc/gitconfig")
    ]
    if any(k.startswith("GIT_CONFIG_KEY_") or k == "GIT_CONFIG_PARAMETERS" for k in os.environ):
        return None
    try:
        for config in configs:
            if config.is_symlink():
                return None
            try:
                with config.open("rb") as source:
                    raw = source.read(65537)
            except FileNotFoundError:
                continue
            if len(raw) > 65536 or b"excludesfile" in raw.lower() or b"[include" in raw.lower():
                return None
        ignore = xdg / "git/ignore"
        if ignore.is_symlink():
            return None
    except OSError:
        return None
    return [*configs, ignore]


def _private_key(root: Path, rel: str):
    """Plain stats (no process) of what decides whether git tracks and ignores root/rel: the repository itself
    (_git_state_key: .git, its config and HEAD, GIT_ variables), its index, its info/exclude, and the .gitignore
    of every folder from the file up to the top of the repository. None = cannot tell cheaply (no repository
    folder found, a .git file or link, an unreadable entry): then git is asked every time."""
    base = _git_state_key(root)
    if base is None:
        return None
    try:
        real = Path(os.path.realpath(root))
        top = next((d for d in (real, *real.parents) if os.path.isdir(d / ".git")), None)
        if top is None:
            return None
        global_inputs = _global_ignore_inputs(top)
        if global_inputs is None:
            return None
        files = [top / ".git" / "index", top / ".git" / "info" / "exclude", *global_inputs]
        d = (real / rel).parent
        while True:
            files.append(d / ".gitignore")
            if d == top or d.parent == d:
                break
            d = d.parent
        stamps: list = []
        for f in files:
            try:
                st = os.lstat(f)
                stamps.append((str(f), st.st_ino, st.st_mode, st.st_mtime_ns, st.st_size))
            except FileNotFoundError:
                stamps.append(None)
    except OSError:
        return None
    return (base, tuple(stamps))


# ORCH-2384: "does git track this file" was asked once per private file (9 processes for one relay pull that
# passes a message on, plus the ticket listing again and again). ONE listing of every tracked name under .orch
# answers them all. It is kept like the answers above: for a moment, and only while the repository files and
# the index are unchanged. The listing can only say "tracked" more often than git's own path question (names
# compare without case and without the Unicode form; an entry that is a parent of the path counts too), never
# less: "tracked" is the safe direction for every caller. No listing (no key, git failed) = ask path by path.
_TRACKED_SEEN: dict[str, tuple[tuple, float, tuple[frozenset, frozenset]]] = {}
_TRACKED_MAX = 64


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _index_key(root: Path):
    """Plain stats of what decides which files git tracks here: the repository itself (_git_state_key) and its
    index. None = cannot tell cheaply."""
    base = _git_state_key(root)
    if base is None:
        return None
    try:
        real = Path(os.path.realpath(root))
        top = next((d for d in (real, *real.parents) if os.path.isdir(d / ".git")), None)
        if top is None:
            return None
        try:
            st = os.lstat(top / ".git" / "index")
            stamp = (st.st_ino, st.st_mode, st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            stamp = None
    except OSError:
        return None
    return (base, stamp)


def _orch_tracked(root: Path) -> tuple[frozenset, frozenset] | None:
    """Every name the index holds under .orch (any spelling of the folder), relative to root: (as git spells
    them, folded for comparing). One git process, kept for a moment while the index is unchanged. None = no
    listing: the caller asks git about its own path as before. Only call inside a git work tree."""
    key = _index_key(root)
    if key is None:
        return None
    name = os.path.realpath(root)
    hit = _TRACKED_SEEN.get(name)
    if hit and hit[0] == key and 0 <= time.monotonic() - hit[1] < PRIVATE_KEEP:
        return hit[2]
    rc, raw, _ = _safegit().run_bytes(["ls-files", "-z", "--", ":(icase,literal).orch"], root, 10)
    if rc != 0:  # too long, a timeout, a refusal: path by path, with the refusals of before
        return None
    names = frozenset(os.fsdecode(n) for n in raw.split(b"\0") if n)
    got = (names, frozenset(_fold(n) for n in names))
    if _index_key(root) == key:  # the index changed while git read it: this answer is used once, not kept
        if len(_TRACKED_SEEN) >= _TRACKED_MAX:
            _TRACKED_SEEN.clear()
        _TRACKED_SEEN[name] = (key, time.monotonic(), got)
    return got


def _orch_listed(root: Path, rel: str) -> bool | None:
    """Does the index hold root/rel, a file below it, or an entry that is one of its parent folders? None when
    the listing cannot answer (rel is not a plain path under .orch, or there is no listing)."""
    parts = rel.split("/")
    if _ascii_lower(parts[0]) != ".orch" or len(parts) < 2 or any(p in ("", ".", "..") for p in parts):
        return None
    if "\\" in rel or any(c in rel for c in "*?[]"):  # git reads these as a pattern: ask git itself
        return None
    names = _orch_tracked(root)
    if names is None:
        return None
    folded = [_fold(p) for p in parts]
    if any("/".join(folded[:i]) in names[1] for i in range(1, len(folded) + 1)):
        return True
    below = "/".join(folded) + "/"
    return any(n.startswith(below) for n in names[1])


def _private_kept(root: Path, rel: str, key) -> bool:
    seen = _PRIVATE_SEEN.get((os.path.realpath(root), rel))
    return bool(seen and seen[0] == key and 0 <= time.monotonic() - seen[1] < PRIVATE_KEEP)


def _private_keep(root: Path, rel: str, key) -> None:
    if len(_PRIVATE_SEEN) >= _PRIVATE_MAX:
        _PRIVATE_SEEN.clear()
    _PRIVATE_SEEN[(os.path.realpath(root), rel)] = (key, time.monotonic())


def _probes_ignored(root: Path) -> bool:
    """In a git repo: git itself says the secrets and run folders are ignored (a team .gitignore with a `!` line
    can undo our rules). True outside a git repo (nothing to leak into)."""
    if not _in_git_repo(root):
        return True
    return _ignored_all(root, list(PROBES)) or all(_ignored(root, p) for p in PROBES)


def git_visible(root: Path) -> list[str]:
    """Files under .orch that git would show as new (neither ignored nor tracked): team files such as
    workspace.toml, ask-when.md or checks/. Empty outside a git repo or when git cannot say."""
    try:
        if not _in_git_repo(root):
            return []
        rc, out, _ = _safegit().run_bytes(
            ["ls-files", "--others", "--exclude-standard", "-z", "--", ".orch"], root, 10
        )
    except Refused:
        return []
    if rc != 0:
        return []
    names = [n.decode("utf-8", "replace") for n in out.split(b"\0") if n]
    return sorted(n for n in names if not any(c in n for c in "\r\n"))[:5]


def git_visible_warning(root: Path) -> str | None:
    """One plain line naming the files git would commit under .orch, or None."""
    seen = git_visible(root)
    if not seen:
        return None
    return (
        "Git sees new orch files that it would commit: "
        + ", ".join(seen)
        + ". Add them to .git/info/exclude to keep them local."
    )


def check_private_path(root: Path, path: Path, known: frozenset = frozenset()) -> None:
    """Right before a private write: the file stays under root/.orch with no link on the way, and in a git repo
    git ignores this exact file and does not track it. `known`: what protect_local(also=this file) already heard
    from git for this exact path in this write; those questions are not asked twice."""
    base = root / ".orch"
    # Not Path.relative_to alone: Windows paths compare without case, so ".ORCH/..." would pass. The project folder
    # compares as the OS does; the ".orch" part itself must be spelled exactly.
    full, top = os.path.normpath(path.absolute()), os.path.normpath(base.absolute())
    if (
        not os.path.normcase(full).startswith(os.path.normcase(top) + os.sep)
        or full[len(top) - 5 : len(top)] != ".orch"
    ):
        raise Refused(f"{path} is not inside .orch; orch will not store private files there.")
    rel_in = Path(full[len(top) + 1 :])
    if ".." in path.parts or ".." in rel_in.parts:
        raise Refused(f"{path} is not a plain path; orch will not store private files there.")
    # Windows aliases: "x." and "x " name x, and an 8.3 short name (SECRE~1) names another folder. Never written.
    if any("~" in p or p != p.rstrip(". ") for p in rel_in.parts):
        raise Refused(f"{path} is not a plain path; orch will not store private files there.")
    cur = base
    if is_link(cur):
        raise Refused(f"{cur} is a link; orch will not store private files there.")
    for part in rel_in.parts:
        cur = cur / part
        if is_link(cur):
            raise Refused(f"{cur} is a link; orch will not store private files there.")
    if not _inside(base, cur) and cur.exists():
        raise Refused(f"{path} points outside .orch; orch will not store private files there.")
    # The names on disk, not only in the string: on a case-insensitive disk (macOS, Windows) .orch/secrets opens a
    # folder spelled .ORCH/Secrets, and a short name or a trailing dot opens another one. Every part that exists
    # must carry exactly this name in its folder.
    parent = root
    for part in (".orch", *rel_in.parts):
        if not os.path.lexists(parent / part):
            break
        try:
            names = os.listdir(parent)
        except OSError:
            raise Refused(f"orch cannot list {parent}. Nothing was stored.") from None
        if part not in names:
            raise Refused(
                f"{parent / part} is spelled differently on disk; orch will not store private files there."
            )
        parent = parent / part
    if not _in_git_repo(root):
        return
    rel = path.absolute().relative_to(root.absolute()).as_posix()
    listed = None if ("untracked", rel) in known else _orch_listed(root, rel)
    if ("untracked", rel) in known:
        rc = 1
    elif listed is not None:
        rc = 0 if listed else 1  # ORCH-2384: the one listing of this command
    else:
        rc, _, _ = _safegit().run_bytes(  # .ORCH/... tracked is this file too (icase)
            ["ls-files", "--error-unmatch", "--", f":(icase){rel}"], root, 10
        )
    if rc not in (0, 1):
        raise Refused(
            _refusal_text(
                root, "git could not say whether private files are tracked here. Nothing was stored."
            )
        )
    if (("ignored", rel) not in known and not _ignored(root, rel)) or rc == 0:
        raise Refused(
            f"git would not leave {rel} alone (a .gitignore of the project shows it, or it is tracked). "
            "Nothing was stored."
        )


def glob_escape(text: str) -> str:
    """A name with glob characters stays literal in a gitignore line."""
    return re.sub(r"([\\\[\]*?!#])", r"\\\1", text)


SKILL_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")


# What `orch private` looks at: the personal files a team repo should not hold (paths relative to the project).
PRIVATE_FILES = (
    (".orch/tickets", "tickets"),
    (".orch/ticket-counter.json", "ticket-counter.json"),
    (".orch/config.toml", "config.toml"),
    (".orch/addons.json", "addons.json"),
)

# The .orch files a team repository may track (lowercase). Every other tracked file under .orch is private.
TEAM_FILES = (
    ".orch/.gitignore",  # a committed one is the team's: protect_local reads it and then uses .git/info/exclude
    ".orch/workspace.toml",  # team mode: the workspace settings the team shares
)


def _ascii_lower(text: str) -> str | None:
    """A-Z lowered, nothing else; None for any non-ASCII character (no Unicode case folding: U+212A is not k)."""
    if not text.isascii():
        return None
    return text.translate(_ASCII_LOWER)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def is_team_file(rel: str) -> bool:
    """A project-relative path that a team repo may track (not something `orch private move` takes out).
    ASCII case variants only; a name with any non-ASCII character is never a team file."""
    return _ascii_lower(rel) in TEAM_FILES


def _canonical(name: str) -> bool:
    """An index name as git itself would write it under .orch: no empty, `.` or `..` part, no leading or
    trailing slash, no backslash. Never normalised: git normalises `:(literal)` pathspecs, so `.orch/../x`
    would remove x."""
    if "\\" in name:
        return False
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    return _ascii_lower(parts[0]) == ".orch"


def tracked_private(root: Path) -> list[str]:
    return _tracked_private(root)[0] or []


def _tracked_private(root: Path) -> tuple[list[str] | None, str | None]:
    """The ONE discovery of the orch files that git already tracks in this folder's repo and that are not shared
    with the team (shared: TEAM_FILES, .orch/.gitignore and workspace.toml): the personal files and any other file
    under .orch, any case variant of .orch included (project-relative, exactly as the index spells them, sorted,
    at most 2000 per call). ([], None) outside a git repo; (None, why) when git cannot say, the listing is too
    long, or the index holds a name that is not canonical (the trust check is `_tracked`)."""
    try:
        if not _in_git_repo(root):
            return [], None
    except Refused:
        return None, "orch could not check which orch files the team repo holds. Nothing was changed."
    sg = _safegit()
    rc, raw, _ = sg.run_bytes(["ls-files", "-z", "--", ":(icase,literal).orch"], root, 20)
    if rc == sg.TOO_LONG:
        return None, (
            "The team repo lists too many orch files for orch to check at once. Nothing was changed. "
            "Look at: git ls-files .orch"
        )
    if rc != 0:
        return None, "orch could not check which orch files the team repo holds. Nothing was changed."
    names = sorted({os.fsdecode(n) for n in raw.split(b"\0") if n})
    bad = [n for n in names if not _canonical(n)]
    if bad:
        return None, (
            f"The team repo's index holds a file name orch does not accept ({bad[0]!r}). Nothing was changed. "
            "Look at: git ls-files .orch"
        )
    return [n for n in names if not is_team_file(n)][:2000], None


def private_tracked(root: Path) -> list[str] | None:
    """Public for add-ons (sync's needs-move uses exactly this): the tracked orch files not shared with the team,
    or None when git cannot say or the index holds a name that is not canonical."""
    return _tracked_private(root)[0]


def private_summary(root: Path) -> dict:
    """{"files": [...], "counts": {"tickets": 3, "config.toml": 1, "other": 2}, "config_tracked": bool}: the orch
    files the team repo holds that are not shared with the team ("other" counts the private files outside the four
    personal paths; .orch/.gitignore and workspace.toml are the team's and not counted)."""
    files = tracked_private(root)
    counts: dict[str, int] = {}
    for f in files:
        low = f.lower()
        label = next(
            (lb for rel, lb in PRIVATE_FILES if low == rel or low.startswith(rel + "/")),
            "other",
        )
        counts[label] = counts.get(label, 0) + 1
    return {"files": files, "counts": counts, "config_tracked": _tracked(root, ".orch/config.toml")}


def private_words(summary: dict) -> str:
    """One plain line: what is committed."""
    parts = []
    for label, n in summary["counts"].items():
        if label == "tickets":
            parts.append(f"{n} ticket file{'s' if n != 1 else ''}")
        elif label == "other":
            parts.append(f"{n} other orch file{'s' if n != 1 else ''}")
        else:
            parts.append(label)
    return "Committed in your team repo: " + ", ".join(parts) + "."


def move_to_private(root: Path, by: str | None = None) -> list[str]:
    """`git rm --cached` for the orch files the team repo tracks that are not shared with the team (shared:
    .orch/.gitignore, workspace.toml; those stay tracked). The files stay on disk; nothing is committed (the
    removal is the person's to commit); older commits keep their copies. Returns the paths."""
    files, why = _tracked_private(
        root
    )  # the same discovery as sync's needs-move; names as the index spells them
    if files is None:
        raise Refused(why)
    if not files:
        return []
    protect_local(root)  # the ignore rules first, so the files do not turn into "new files" afterwards
    for i in range(0, len(files), 200):
        chunk = files[i : i + 200]
        rc, _, _ = _safegit().run(
            ["rm", "--cached", "-f", "-q", "--", *[f":(literal){f}" for f in chunk]],
            root,
            60,
            read_only=False,  # filters stay ON: rm --cached re-hashes stat-dirty files (the clean filter runs)
        )
        if rc != 0:
            if i:
                raise Refused(
                    f"git removed {i} file{'s' if i != 1 else ''} from the team repo, then stopped. "
                    "Run orch private move again, or look at: git status"
                )
            raise Refused("git could not remove the files from the team repo. Nothing was changed.")
    left = _tracked_private(root)[0]
    if left is None:  # git cannot say now: do not claim anything was moved
        raise Refused("git ran, but orch could not check what was removed. Look at: git status")
    still = set(left)
    return [f for f in files if f not in still]  # what really left the index


def safe_skill_name(name: str) -> bool:
    return bool(SKILL_NAME.fullmatch(name)) and name not in {".", ".."}


def skip_note(what: str) -> None:
    print(f"orch: skipped {what} (unusual name or folder not made by orch)", file=sys.stderr)


def _is_ours_copy(dest: Path, root: Path) -> bool:
    """A folder orch may delete: it has the copy marker, no git-tracked file and no file newer than the marker."""
    mark = dest / COPY_MARK
    if not mark.is_file() or is_link(mark):
        return False
    try:
        return _is_ours_copy_checked(dest, root, mark)
    except Refused:
        return False


def _is_ours_copy_checked(dest: Path, root: Path, mark: Path) -> bool:
    try:
        mt = mark.stat().st_mtime
        listed = set(mark.read_text(encoding="utf-8").splitlines()[1:])
        for dp, _dns, fns in os.walk(dest, followlinks=False):
            for fn in fns:
                p = Path(dp) / fn
                rel_f = p.relative_to(dest).as_posix()
                if rel_f in (COPY_MARK, COPY_PART) or rel_f in KEEP_IN_COPY.get(dest.name, ()):
                    continue
                if rel_f not in listed or p.lstat().st_mtime > mt:  # a file orch did not copy is the user's
                    return False
    except (OSError, UnicodeDecodeError):
        return False
    try:
        rel = dest.relative_to(root).as_posix()
    except ValueError:
        return False
    return not _tracked(root, rel)


def protect_local(
    root: Path, lines: list[str] | None = None, also: str | None = None
) -> frozenset[tuple[str, str | None]]:
    """Keep secrets and other local files out of git. Fails closed: when neither .orch/.gitignore nor
    .git/info/exclude can be written, it refuses (so no secret is stored unprotected). `lines` are the
    extra root-relative patterns for the exclude block (links, local instruction files).
    `also`: the root-relative path of a private file about to be written. It is asked in the same git processes
    (one ls-files, one check-ignore instead of six processes per write, #1055 #1325); the answers git gave for it
    come back as ("untracked", also) / ("ignored", also) for check_private_path. An empty set: ask again there."""
    if lines is None:  # a rewrite keeps every orch-owned exclude line (skill links, local instruction files)
        try:
            from orch import skills

            lines = skills._exclude_lines(root)
        except (Refused, OSError, ValueError, KeyError):
            lines = None
    known: set[tuple[str, str | None]] = set()
    key = _private_key(root, also) if also else None
    kept = key is not None and _private_kept(root, also, key)
    try:
        if kept or (also and _in_git_repo(root) and _untracked_all(root, [".orch/.gitignore", also])):
            known.add(("untracked", also))
    except Refused:
        pass  # each question below asks again and refuses as before
    ignore = [*ORCH_IGNORE, *_general_lines(root)]
    text = "# orch: local files, never committed (written by orch)\n" + "\n".join(ignore) + "\n"
    ok = False
    try:
        p = root / ".orch" / ".gitignore"
        if is_link(root / ".orch"):
            raise Refused("link")
        if ("untracked", also) not in known and _tracked(root, ".orch/.gitignore"):
            pass  # the team owns this one: leave it, rely on .git/info/exclude
        else:
            if not (p.is_file() and not is_link(p) and p.read_text(encoding="utf-8") == text):
                write_text(p, text)
            ok = True
    except (Refused, OSError, UnicodeDecodeError):
        pass
    try:
        core = [".orch/" + ln.rstrip("/") + ("/" if ln.endswith("/") else "") for ln in ignore[1:]]
        if exclude_set(root, "core", list(dict.fromkeys([*core, *(lines or [])]))):
            ok = True
    except (Refused, OSError, UnicodeDecodeError):
        pass
    if ok and kept and _private_key(root, also) == key:
        known.add(("ignored", also))  # git said so moments ago and nothing it reads has changed since
    elif ok and also and _in_git_repo(root) and _ignored_all(root, [*PROBES, also]):
        known.add(
            ("ignored", also)
        )  # the probes and the file in one process (after the rules above are written)
        if key is not None and ("untracked", also) in known and _private_key(root, also) == key:
            _private_keep(root, also, key)  # only a full yes, and only when this call changed no rule file
    elif ok and not _probes_ignored(root):
        ok = False
    if not ok:
        raise Refused(
            "orch cannot keep its private files out of git here (.orch/.gitignore and .git/info/exclude "
            "could not be written, or a .gitignore of the project makes them visible again). Nothing was stored."
        )
    return frozenset(known)


# ------------------------------------------------------------------ links (or copies) to skill folders


def _link_dir(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        # No junction: Windows refuses to traverse one made by an unprivileged process (WinError 448,
        # "untrusted mount point", #438), and orch's own reparse-point refusals would reject it as well.
        _copy_dir(target, link)
        return
    try:
        os.symlink(os.path.relpath(target, link.parent), link, target_is_directory=True)
    except OSError:
        _copy_dir(target, link)


def _own_junction(dest: Path, target: Path) -> bool:
    """Windows: `dest` is a junction that an older orch made to `target`. Read with readlink, never traversed."""
    if sys.platform != "win32" or dest.is_symlink() or not is_link(dest):
        return False
    try:
        got = os.readlink(dest)
    except OSError:
        return False
    want = {_norm_win(target.absolute())}
    try:
        want.add(
            _norm_win(target.resolve())
        )  # old orch made the junction with resolve(); target is never the junction
    except OSError:
        pass
    return _norm_win(got) in want


def _norm_win(p: object) -> str:
    return os.path.normcase(os.path.normpath(str(p).removeprefix("\\\\?\\")))


def _copy_dir(src: Path, dst: Path) -> None:
    """Where links are not allowed: a copy that orch keeps in sync (it owns it: COPY_MARK).
    The marker is written first and each file is copied to COPY_PART, gets the marker's time and only then moves
    into place, so a copy that breaks off part way (even in the middle of a file) is still orch's and the next run
    replaces it (ORCH-1787, ORCH-2011)."""
    dirs: list[Path] = []
    files: list[Path] = []
    for dp, dns, fns in os.walk(src, followlinks=False):
        d = Path(dp)
        rel = d.relative_to(src)
        dns[:] = [n for n in dns if not is_link(d / n)]  # never descend into a directory link
        dirs += [rel / n for n in dns]
        files += [rel / n for n in fns if not is_link(d / n) and (d / n).is_file()]
    dst.mkdir(parents=True, exist_ok=True)
    mark = dst / COPY_MARK
    mark.write_text(
        "\n".join(["orch keeps this copy in sync with .orch/harness/skills", *(f.as_posix() for f in files)])
        + "\n",
        encoding="utf-8",
    )
    mt = mark.stat().st_mtime
    for rel in dirs:
        (dst / rel).mkdir(parents=True, exist_ok=True)
    part = dst / COPY_PART
    for rel in files:
        try:
            shutil.copyfile(src / rel, part)
            os.utime(part, (mt, mt))  # not newer than the marker: still orch's copy
            os.replace(part, dst / rel)
        except BaseException:
            try:
                part.unlink()
            except OSError:
                pass
            raise


def _empty_tree(dest: Path) -> bool:
    """A folder with no file and no link anywhere inside (left behind by a copy that broke off)."""
    try:
        for dp, dns, fns in os.walk(dest, followlinks=False):
            if fns or any(is_link(Path(dp) / n) for n in dns):
                return False
    except OSError:
        return False
    return True


KEEP_IN_COPY = {"orch-relay": ("workspaces.json",)}  # files an add-on writes into its skill folder


def _keep_files(dest: Path) -> dict[str, bytes]:
    out = {}
    for fn in KEEP_IN_COPY.get(dest.name, ()):
        f = dest / fn
        if not is_link(f) and f.is_file():
            out[fn] = f.read_bytes()
    return out


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def _is_legacy_orch_skill(dest: Path, root: Path) -> bool:
    """A plain folder an older orch copied (no marker): an orch-* name, a SKILL.md whose own name is the folder's,
    no link inside, not tracked by the team's git. Anything else is the user's."""
    if not dest.name.startswith("orch-") or not dest.is_dir():
        return False
    skill = dest / "SKILL.md"
    try:
        if is_link(skill) or not skill.is_file():
            return False
        head = skill.read_text(encoding="utf-8").split("---", 2)
        if len(head) < 3 or f"name: {dest.name}" not in head[1].splitlines():
            return False
        for dp, dns, fns in os.walk(dest, followlinks=False):
            if any(is_link(Path(dp) / n) for n in (*dns, *fns)):
                return False
        rel = dest.relative_to(root).as_posix()
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    return not _tracked(root, rel)


def _set_aside_legacy(dest: Path, root: Path) -> None:
    """Move the old folder under .orch/harness/replaced-skills so nothing is lost."""
    import time

    keep = harness_dir(root) / "replaced-skills"
    check_harness(root, keep)  # .orch, harness and this folder: real folders inside the project, no links
    keep.mkdir(parents=True, exist_ok=True)
    check_harness(root, keep)
    shutil.move(str(dest), str(keep / f"{dest.name}-{time.strftime('%Y%m%d-%H%M%S')}"))


def link_skill(root: Path, where: str, name: str, target: Path | None = None) -> None:
    """<where>/<name> -> .orch/harness/skills/<name> (or target). Never replaces a folder or file that is not orch's."""
    target = target or harness_dir(root) / "skills" / name
    parent = root / where
    if not _inside(root, parent):  # resolve() follows a linked ancestor even when the folder is not there yet
        raise Refused(f"{parent} points outside this project; orch will not write there.")
    if is_link(parent):
        return  # the team links the whole folder (to .agents/skills or elsewhere): nothing of ours goes into it
    dest = parent / name
    kept: dict[str, bytes] = {}
    if _own_junction(dest, target):
        os.rmdir(dest)  # removes the junction itself, never its target; a copy replaces it just below
    elif is_link(dest):
        if _same(dest, target):
            return
        raise Refused(f"{dest} is a link to somewhere else; orch will not replace it.")
    if dest.exists():
        if (dest / COPY_MARK).is_file() and _is_ours_copy(dest, root):
            kept = _keep_files(dest)
            shutil.rmtree(dest)
        elif dest.is_dir() and _empty_tree(dest):
            shutil.rmtree(dest)  # an empty folder holds nothing of the user's: free to replace
        elif name == "orch-relay" and dest.is_dir() and not (dest / "SKILL.md").exists():
            # only the directory the relay wrote before its skill came: move that one file into the harness
            for p in list(dest.iterdir()):
                if p.name == "workspaces.json" and p.is_file() and not is_link(p):
                    target.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(p), str(target / p.name))
            if any(dest.iterdir()):
                raise Refused(f"{dest} holds files that are not orch's; orch will not replace it.")
            dest.rmdir()
        elif _is_legacy_orch_skill(dest, root):
            # an older orch copied it without a marker: keep a copy, then replace
            _set_aside_legacy(dest, root)
        else:
            raise Refused(f"{dest} is not orch's; orch will not replace it. Nothing was changed there.")
    _link_dir(dest, target)
    for fn, data in kept.items():
        (dest / fn).write_bytes(data)  # same rule as sync_copies: the add-on's file wins


def unlink_skill(root: Path, where: str, name: str) -> None:
    parent = root / where
    if is_link(parent) or (parent.exists() and not _inside(root, parent)):
        return
    dest = parent / name
    if is_link(dest):
        if sys.platform == "win32":
            os.rmdir(dest)
        else:
            dest.unlink()
    elif dest.is_dir() and (dest / COPY_MARK).is_file():
        if _is_ours_copy(dest, root):
            shutil.rmtree(dest)
        else:
            skip_note(f"{dest} (it has files of yours)")


def sync_copies(root: Path, wheres: list[str], skip: frozenset[str] | set[str] = frozenset()) -> None:
    """Refresh the copies (Windows without links) from the harness; names in skip are turned off (no copy)."""
    sk = harness_dir(root) / "skills"
    if not sk.is_dir():
        return
    for where in wheres:
        for s in sorted(p for p in sk.iterdir() if p.is_dir() and p.name not in skip):
            dest = root / where / s.name
            if is_link(root / where) or not _inside(root, root / where):
                continue
            if is_link(dest):
                if _own_junction(dest, s):
                    os.rmdir(dest)
                    _copy_dir(s, dest)
                continue  # a link is never traversed (WinError 448 on a junction, #438)
            if dest.is_dir() and (dest / COPY_MARK).is_file():
                if not _is_ours_copy(dest, root):
                    skip_note(f"{dest} (it has files of yours)")
                    continue
                keep = _keep_files(dest)
                shutil.rmtree(dest)  # rebuilt whole: deleted files go, a planted link inside is gone
                _copy_dir(s, dest)
                for fn, data in keep.items():
                    (dest / fn).write_bytes(data)


# ------------------------------------------------------------------ local instruction file


def write_local_file(root: Path, fn: str, line: str | None, harness_root: Path | None = None) -> bool:
    """The local-only instruction file: our marked block imports AGENTS.md (when the team has no shared sibling file of
    the same name without ".local" and an AGENTS.md) and the orch block. Other text in the file is kept. Returns False when skipped."""
    path = root / fn
    if is_link(path) or (path.exists() and not path.is_file()):
        return False
    text = _read(path)
    local = ".local." in fn
    if text and LOCAL_MARK[0] not in text and not local:
        return False  # a file somebody else owns: not ours to edit
    lines = []
    team_file = (
        local and (root / fn.replace(".local", "")).exists()
    )  # the team's own file: the tool reads it already
    if line and (root / "AGENTS.md").is_file() and not team_file:
        lines.append(line)
    if combined(harness_root or root):
        imp = HARNESS / "AGENTS.orch.md"
        if harness_root:
            # a separate copy has no .orch/harness of its own. It gets the workspace's AGENTS.orch.md as a
            # file of its own, imported relatively: an import outside the folder the tool runs in makes the
            # agent tool ask to allow external imports, and an unattended helper hangs there
            own = root / COPY_HARNESS
            if is_link(own) or (own.exists() and not own.is_dir()) or is_link(own / "AGENTS.orch.md"):
                return False
            own.mkdir(exist_ok=True)
            src = harness_root / HARNESS / "AGENTS.orch.md"
            body = _read(src) if src.is_file() and not is_link(src) else ""
            if _read(own / "AGENTS.orch.md") != body:
                write_text(own / "AGENTS.orch.md", body)
            imp = Path(COPY_HARNESS) / "AGENTS.orch.md"
        lines.append(f"@{imp.as_posix()}")
    if not lines and LOCAL_MARK[0] not in text:
        return path.exists()  # nothing to say yet: do not make the file
    block = "\n".join([LOCAL_MARK[0], *lines, LOCAL_MARK[1]]) + "\n"
    rx = re.compile(re.escape(LOCAL_MARK[0]) + r".*?" + re.escape(LOCAL_MARK[1]) + r"\n?", re.S)
    if rx.search(text):
        new = rx.sub(lambda _m: block, text, count=1)
    else:
        new = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block
    if new != text:
        if local_file_left(root, fn):
            return False
        write_text(path, new)
    return True


def local_file_left(root: Path, fn: str) -> str | None:
    """Why orch leaves the local instruction file `fn` alone, or None (R1.4: `git status` stays clean). A file
    git tracks is the team's; a new one git would show (a `!` line in the team's .gitignore beats
    .git/info/exclude) is not made. Asks git, so only call it when orch is about to write the file."""
    path = root / fn
    try:
        if path.exists() or is_link(path):
            if _tracked(root, fn):
                return f"{fn} is part of your team's files (tracked by git): orch left it as it is."
            return None
        if _in_git_repo(root) and not _ignored(root, fn):
            return f"Git would show a new {fn} (your .gitignore lets it in): orch did not make it."
    except Refused:
        return f"orch cannot ask git whether {fn} stays out of git: orch did not make it."
    return None


# ------------------------------------------------------------------ Share with team


def _marked(text: str, marks: tuple[str, str]) -> re.Pattern:
    return re.compile(re.escape(marks[0]) + r".*?" + re.escape(marks[1]) + r"\n?", re.S)


def share_state(root: Path) -> bool:
    p = root / "AGENTS.md"
    return p.is_file() and not is_link(p) and SHARE_MARK[0] in p.read_text(encoding="utf-8")


ATTR_MARK = ("# orch:begin share", "# orch:end share")
CREATED = (
    Path(".orch") / "harness" / "share-created-agents"
)  # AGENTS.md did not exist before "Share with team"


def share_on(root: Path) -> None:
    for fn in ("AGENTS.md", ".gitattributes"):
        p = root / fn
        if is_link(p):
            raise Refused(f"{p} is a link; orch will not write through it.")
    block = f"{SHARE_MARK[0]}\n{SHARE_TEXT}\n{SHARE_MARK[1]}\n"
    p = root / "AGENTS.md"
    existed = p.is_file()
    text = _read(p)
    if SHARE_MARK[0] not in text:
        write_text(p, (text.rstrip("\n") + "\n\n" if text.strip() else "") + block)
        if not existed:
            check_harness(root)
            write_text(root / CREATED, "1\n")
    g = root / ".gitattributes"
    gt = _read(g)
    if ATTR_MARK[0] not in gt:
        write_text(
            g,
            (gt.rstrip("\n") + "\n" if gt.strip() else "") + f"{ATTR_MARK[0]}\n{ATTR_LINE}\n{ATTR_MARK[1]}\n",
        )


def share_off(root: Path) -> None:
    p = root / "AGENTS.md"
    if p.is_file() and not is_link(p):
        text = _read(p)
        new = _marked(text, SHARE_MARK).sub("", text, count=1)
        if new != text:
            new = new.rstrip("\n")
            created = (root / CREATED).is_file() and not is_link(root / CREATED)
            if new.strip() or not created:
                write_text(p, new + "\n" if new.strip() else "")
            else:
                p.unlink()  # orch made this file for the share: it goes with it
            (root / CREATED).unlink(missing_ok=True)
    g = root / ".gitattributes"
    if g.is_file() and not is_link(g):
        text = _read(g)
        new = re.sub(
            re.escape(ATTR_MARK[0]) + r".*?" + re.escape(ATTR_MARK[1]) + r"\n?", "", text, count=1, flags=re.S
        )
        if new != text:
            if new.strip():
                write_text(g, new)
            else:
                g.unlink()
