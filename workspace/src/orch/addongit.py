"""Add-ons from a git link (ORCH-4320, concept ORCH-3575 sections 2-5 and 9).

`orch addon add <link>[#<add-on>][@<branch, tag or commit>]` fetches ONE commit with the person's own git
(their ssh key or git login: orch never holds a password), reads the add-on WITHOUT running any of its code,
shows a card of what it adds, and on the person's yes:

* copies the add-on folder into the guarded home (addonsnap: the content hash is what the yes is bound to;
  one changed byte turns it off here until someone adds it again);
* builds the add-on its OWN Python environment (`<orch home>/addon-envs/<name>/<commit12>-<hash8>/`) from its
  `uv.lock`: only packages from PyPI, wheels only, every one pinned by hash. The add-on package itself is
  never built or installed: one `.pth` line points the environment at the copy, so the code that runs is
  byte for byte what the card was made from. orch's own environment is never touched (no reinstall, no
  restart);
* starts it with a cleaned environment (no keys, tokens or dashboard login of the person).

Update (`orch addon update`) shows what changed (new permissions marked) and keeps the previous version, so
`orch addon back` is one step. Nothing updates by itself. Permissions are what the author SAYS the add-on
uses: orch shows them, it does not enforce them (an add-on is a program that runs as you).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

from orch import addons, addonsnap, safegit, term
from orch.errors import Refused

ENVS = "addon-envs"
FETCH = "addon-fetch"
INDEX = "orch-marketplace.toml"
LOCK = "uv.lock"
PYPI = "https://pypi.org/simple"
ENV_MARK = ".orch-addon-env.json"
ENV_DIR_RE = re.compile(r"[0-9a-f]{12}-[0-9a-f]{8}")
SHA_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
PKG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
PKG_VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+!_-]{0,63}")
HASH_RE = re.compile(r"sha256:[0-9a-f]{64}")
SCP_RE = re.compile(r"(?P<user>[A-Za-z0-9._-]{1,64})@(?P<host>[A-Za-z0-9.-]{1,253}):(?P<path>[^\s:]{1,300})")
URL_RE = re.compile(
    r"(?P<scheme>https|ssh)://(?:(?P<user>[A-Za-z0-9._%-]{1,64})@)?(?P<host>[A-Za-z0-9.-]{1,253})"
    r"(?::(?P<port>[0-9]{1,5}))?(?P<path>/[^\s]{1,300})"
)
WIN_RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?")
MAX_TREE_FILES = 5000
MAX_TREE_FILE = 5 * 1024 * 1024
MAX_TREE_TOTAL = 50 * 1024 * 1024
MAX_LOCK = 1024 * 1024
MAX_PACKAGES = 300
MAX_SKILL = 32 * 1024
PERMISSION_KINDS = ("network", "reads", "programs", "secrets")
PERMISSION_WORDS = {
    "network": "Talks to",
    "reads": "Reads",
    "programs": "Runs the programs",
    "secrets": "Uses the keys",
}
NOT_CHECKED = "It runs code on this computer as you. orch did not check it."
# the variables an outside add-on's process keeps (any case on Windows); everything else is dropped: API
# keys, tokens, the dashboard login, ssh agents, a person's virtual environment or Python path
# an environment marker of uv.lock (python_version >= '3.11', sys_platform == 'win32', extra == 'cli'): plain
# characters only, so nothing in it can start a new line or option of the requirements file orch writes
MARKER_RE = re.compile(r"[A-Za-z0-9 _.'\"()<>=!~,*+-]{1,300}")
# 12: what a program needs to reach the network behind a company proxy (no secret of orch's)
KEEP_ENV = frozenset(
    "PATH HOME USERPROFILE USER USERNAME LOGNAME SHELL TMPDIR TMP TEMP SYSTEMROOT SYSTEMDRIVE WINDIR COMSPEC "
    "PATHEXT APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES LANG LANGUAGE TERM TZ XDG_RUNTIME_DIR "
    "NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE ORCH_ADDON ORCH_ROOT ORCH_BIN ORCH_HOME ORCH_HOME_STRICT "
    "ORCH_PREFERRED_PORT ORCH_TEST_GUARD HTTP_PROXY HTTPS_PROXY NO_PROXY ALL_PROXY http_proxy https_proxy "
    "no_proxy all_proxy SSL_CERT_FILE SSL_CERT_DIR REQUESTS_CA_BUNDLE XDG_CONFIG_HOME XDG_DATA_HOME "
    "XDG_CACHE_HOME".split()
)


# ---------------------------------------------------------------- the link


def is_link(text: str) -> bool:
    """Does `text` name a git link (https, ssh, user@host:path, file:///...) rather than a name or folder?"""
    head = text.split("#", 1)[0]
    return head.startswith(("https://", "ssh://", "file://")) or bool(
        SCP_RE.fullmatch(_cut_ref(head)[0]) and not head.startswith(("/", ".", "~"))
    )


def _cut_ref(text: str) -> tuple[str, str | None]:
    """`<link>@<ref>` -> (link, ref): the last @ counts only after the link's last / and :."""
    at = text.rfind("@")
    if at > max(text.rfind("/"), text.rfind(":")):
        return text[:at], text[at + 1 :]
    return text, None


def parse(text: str) -> dict:
    """{link, name, ref, label} of `<link>[#<add-on>][@<ref>]`, refused in plain words when it is none."""
    text = (text or "").strip()
    if not text or len(text) > 400 or any(c.isspace() or ord(c) < 32 for c in text) or text.startswith("-"):
        raise Refused("That is not a git link. Use an https, ssh or file link to a git repository.")
    head, _, tail = text.partition("#")
    name = None
    if tail:
        name, ref = _cut_ref(tail) if "@" in tail else (tail, None)
        link = head
    else:
        link, ref = _cut_ref(head)
    if name is not None and (not addons.NAME_RE.match(name) or name in addons.RESERVED):
        raise Refused(f"'{name}' is not an add-on name.")
    if ref is not None and not REF_RE.fullmatch(ref):
        raise Refused("The version after @ is a branch, a tag or a commit id.")
    return {"link": link, "name": name, "ref": ref, "label": label(link)}


def label(link: str) -> str:
    """Where it comes from, in the words a person sees: host/path, never what the repository calls itself."""
    if link.startswith("file://"):
        p = link[len("file://") :]
        if not p.startswith("/") or ".." in p.split("/"):
            raise Refused("A file link names a folder by its full path: file:///path/to/repo")
        p = p.removesuffix("/")
        return p[1:] if re.match(r"/[A-Za-z]:/", p) else p  # file:///C:/x on Windows reads C:/x
    m = URL_RE.fullmatch(link) or SCP_RE.fullmatch(link)
    if not m:
        raise Refused("That is not a git link. Use an https, ssh or file link to a git repository.")
    if link.startswith("https://") and m["user"]:  # a token in the link would be kept in shared files
        raise Refused(
            "Leave the user name or token out of an https link: orch fetches with your own git sign-in."
        )
    path = m["path"].lstrip("/").removesuffix("/").removesuffix(".git")
    if not path or ".." in path.split("/") or path.startswith("-") or m["host"].startswith("-"):
        raise Refused("That git link has no repository path.")
    return f"{m['host'].lower()}/{path}"


def spec(link: str, name: str | None = None, ref: str | None = None) -> str:
    return link + (f"#{name}" if name else "") + (f"@{ref}" if ref else "")


# ---------------------------------------------------------------- fetch and read


def _fetch_dir() -> Path:
    d = addons.home() / FETCH
    d.mkdir(parents=True, exist_ok=True)
    return d


def _rmtree(p: Path) -> None:
    """Delete a folder orch made, also git's read-only pack files on Windows."""

    def again(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError:
            pass

    shutil.rmtree(p, onerror=again) if p.exists() else None


@contextlib.contextmanager
def fetched(link: str, ref: str | None, pin: str | None = None):
    """(folder, commit) of one fetched commit, checked file by file BEFORE it is written; deleted after.
    `pin`: exactly that commit (the one a card showed): what the branch has now when it is still that commit,
    else that commit by its id (a server that refuses a fetch by id: it changed since the card)."""
    work = _fetch_dir() / secrets.token_hex(8)
    try:
        rc, commit, err = safegit.addon_fetch(link, ref, work)
        if rc != 0:
            raise Refused(_fetch_words(rc, err, ref))
        if pin and commit != pin:
            _rmtree(work)
            rc, commit, err = safegit.addon_fetch(link, pin, work)
            if rc != 0 or commit != pin:
                raise Refused("This add-on changed since you read its card. Read it again.")
        rc, raw, err = safegit.addon_tree(work, commit)
        if rc != 0:
            raise Refused("orch could not read that repository's file list. Nothing was changed.")
        check_tree(raw)
        rc, err = safegit.addon_checkout(work, commit)
        if rc != 0:
            raise Refused("orch could not unpack that repository. Nothing was changed.")
        yield work, commit
    finally:
        _rmtree(work)


def _fetch_words(rc: int, err: str, ref: str | None) -> str:
    low = (err or "").lower()
    if rc == 127:
        return "git is not installed on this computer. Install git, then try again."
    if rc == 124:
        return "Reading that link took too long. Nothing was changed."
    if ref and ("couldn't find remote ref" in low or "not our ref" in low or "no such remote ref" in low):
        return f"There is no version '{ref}' at that link."
    # git's own words for a path with no repository; its next line ("Could not read from remote repository")
    # is no sign-in
    if "does not appear to be a git repository" in low:
        return "There is no repository at that link. Check the link."
    if "could not read" in low or "authentication" in low or "permission denied" in low or "denied" in low:
        return (
            "orch could not sign in at that link with your own git sign-in. "
            "Check that you can open it yourself."
        )
    if "not found" in low or "does not exist" in low:
        return "Nothing was found at that link. Check the link."
    return "orch could not open that link. Check that it is right and that you can open it yourself."


def check_tree(raw: bytes) -> None:
    """Refuse a repository with links, submodules, unsafe names, or too many or too big files, from its file
    list (`git ls-tree -r -z --long`), before any file is written."""
    seen: set[str] = set()
    total = 0
    rows = [r for r in raw.split(b"\0") if r]
    if len(rows) > MAX_TREE_FILES:
        raise Refused("That repository has too many files for an add-on.")
    for row in rows:
        meta, _, path_b = row.partition(b"\t")
        parts = meta.split()
        path = path_b.decode("utf-8", "replace")
        if len(parts) != 4:
            raise Refused("orch could not read that repository's file list. Nothing was changed.")
        mode, _kind, _sha, size = (p.decode("ascii", "replace") for p in parts)
        if mode == "120000":
            raise Refused(f"{path} in that repository is a link. orch adds no add-on with links.")
        if mode == "160000":
            raise Refused(f"{path} in that repository is a submodule. orch adds no add-on with submodules.")
        if mode not in ("100644", "100755"):
            raise Refused(f"{path} in that repository is not a plain file.")
        _check_name(path)
        n = int(size) if size.isdigit() else MAX_TREE_FILE + 1
        if n > MAX_TREE_FILE:
            raise Refused(f"{path} in that repository is too big for an add-on.")
        total += n
        if total > MAX_TREE_TOTAL:
            raise Refused("That repository is too big for an add-on.")
        key = path.casefold()
        if key in seen:
            raise Refused(f"{path} is in that repository twice (names that differ only in case).")
        seen.add(key)


def _check_name(path: str) -> None:
    if not path or len(path) > 200 or "\\" in path or ":" in path or any(ord(c) < 32 for c in path):
        raise Refused(f"The file name {path!r} in that repository is not safe on every computer.")
    for part in path.split("/"):
        if (
            part in ("", ".", "..")
            or part.casefold() in (".git", "git~1")
            or part.endswith((".", " "))
            or WIN_RESERVED.fullmatch(part)
        ):
            raise Refused(f"The file name {path!r} in that repository is not safe on every computer.")


def find_addon(repo: Path, name: str | None) -> Path:
    """The add-on folder inside a fetched repository: one listed in its orch-marketplace.toml (by name, or the
    only one), else the repository itself."""
    index = repo / INDEX
    if index.is_file():
        if index.stat().st_size > 64 * 1024:
            raise Refused(f"{INDEX} in that repository is too big.")
        try:
            data = tomllib.loads(index.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise Refused(f"{INDEX} in that repository cannot be read.") from None
        if data.get("schema") != "orch.marketplace/1":
            raise Refused(f'{INDEX} in that repository needs schema = "orch.marketplace/1".')
        rows = data.get("addon")
        if not isinstance(rows, list) or not rows:
            raise Refused(f"{INDEX} in that repository lists no add-on.")
        listed = {}
        for r in rows:
            if not (
                isinstance(r, dict)
                and isinstance(r.get("name"), str)
                and addons.NAME_RE.match(r["name"])
                and isinstance(r.get("path"), str)
                and addons.PATH_RE.match(r["path"])
            ):
                raise Refused(f"{INDEX} in that repository has an add-on without a valid name and path.")
            listed[r["name"]] = r["path"]
        if name is None:
            if len(listed) > 1:
                names = ", ".join(sorted(listed))
                raise Refused(
                    f"That repository has several add-ons: {names}. Add one with #<name> after the link."
                )
            name = next(iter(listed))
        if name not in listed:
            raise Refused(f"That repository has no add-on '{name}'.")
        folder = (repo / listed[name]).resolve()
        base = repo.resolve()
        if folder == base or base not in folder.parents or not folder.is_dir():
            raise Refused(f"The folder of '{name}' is not inside that repository.")
        return folder
    if (repo / "pyproject.toml").is_file():
        return repo
    raise Refused(f"That repository has no add-on (no {INDEX} and no pyproject.toml).")


def _project_name(folder: Path) -> str:
    try:
        data = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))
        name = data["project"]["name"]
    except (OSError, ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise Refused("The add-on's pyproject.toml has no [project] name.") from None
    if not isinstance(name, str) or not PKG_RE.fullmatch(name):
        raise Refused("The add-on's pyproject.toml has no valid [project] name.")
    return name


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_lock(folder: Path) -> list[dict]:
    """The packages the add-on needs, from its uv.lock, read by orch itself (uv never reads the add-on's own
    settings): [{name, version, hashes, marker}]. Refused unless every package comes from PyPI with a
    hashed wheel, so nothing is built and nothing is fetched that the lock did not pin."""
    f = folder / LOCK
    if not f.is_file():
        raise Refused(
            "The add-on has no uv.lock. An add-on from a link must lock its packages: "
            "run uv lock in its folder."
        )
    if f.stat().st_size > MAX_LOCK:
        raise Refused("The add-on's uv.lock is too big.")
    try:
        data = tomllib.loads(f.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Refused("The add-on's uv.lock cannot be read.") from None
    pkgs = data.get("package")
    if not isinstance(data.get("version"), int) or not isinstance(pkgs, list) or len(pkgs) > MAX_PACKAGES:
        raise Refused("The add-on's uv.lock is not a uv lock file.")
    me = _norm(_project_name(folder))
    by_name: dict[str, dict] = {}
    own = None
    for p in pkgs:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str) or not PKG_RE.fullmatch(p["name"]):
            raise Refused("The add-on's uv.lock has a package without a valid name.")
        n = _norm(p["name"])
        if n == me:
            if p.get("source") not in ({"editable": "."}, {"virtual": "."}):
                raise Refused("In the add-on's uv.lock the add-on itself must be the folder (.).")
            own = p
            continue
        if n in by_name:
            raise Refused(f"The add-on's uv.lock has several versions of {p['name']}; orch needs one.")
        if p.get("source") != {"registry": PYPI}:
            raise Refused(
                f"{p['name']} in the add-on's uv.lock does not come from PyPI. orch adds only PyPI packages."
            )
        if not isinstance(p.get("version"), str) or not PKG_VERSION_RE.fullmatch(p["version"]):
            raise Refused(f"{p['name']} in the add-on's uv.lock has no valid version.")
        wheels = p.get("wheels")
        hashes = [w.get("hash") for w in wheels if isinstance(w, dict)] if isinstance(wheels, list) else []
        if not hashes or not all(isinstance(h, str) and HASH_RE.fullmatch(h) for h in hashes):
            raise Refused(
                f"{p['name']} in the add-on's uv.lock has no hashed wheel. "
                "orch installs ready-made wheels only."
            )
        by_name[n] = {
            "name": p["name"],
            "version": p["version"],
            "hashes": hashes,
            "deps": p.get("dependencies"),
        }
    if own is None:
        raise Refused("The add-on's uv.lock does not include the add-on itself. Run uv lock in its folder.")
    # only what the add-on needs to run (its dependencies and theirs), never its dev or test tools
    want: dict[str, set] = {}

    def walk(deps, marker: str | None) -> None:
        for d in deps if isinstance(deps, list) else []:
            if not isinstance(d, dict) or not isinstance(d.get("name"), str):
                raise Refused("The add-on's uv.lock has a dependency without a name.")
            n = _norm(d["name"])
            if n not in by_name:
                raise Refused(f"The add-on's uv.lock needs {d['name']} but does not lock it.")
            m = d.get("marker")
            if m is not None and (not isinstance(m, str) or len(m) > 300 or not MARKER_RE.fullmatch(m)):
                raise Refused(f"The add-on's uv.lock has an unreadable condition for {d['name']}.")
            mk = f"({marker}) and ({m})" if m and marker else (m or marker)
            if n in want and (None in want[n] or mk in want[n]):
                continue
            want.setdefault(n, set()).add(mk)
            walk(by_name[n]["deps"], mk)

    walk(own.get("dependencies"), None)
    out = []
    for n in sorted(want):
        marks = want[n]
        p = by_name[n]
        marker = None if None in marks else " or ".join(f"({x})" for x in sorted(marks))
        out.append({"name": p["name"], "version": p["version"], "hashes": p["hashes"], "marker": marker})
    return out


def requirements(packages: list[dict]) -> str:
    lines = []
    for p in packages:
        line = f"{p['name']}=={p['version']}"
        if p.get("marker"):
            line += f" ; {p['marker']}"
        lines.append(line + "".join(f" --hash={h}" for h in p["hashes"]))
    return "\n".join(lines) + "\n"


def _helper_text(m: dict) -> str:
    """The text every helper gets from this add-on (its skill and its AGENTS block), refused when too long."""
    base = m["dir"]
    parts = []
    for rel in (f"{m['skill']}/SKILL.md", m["agents_block"]):
        try:
            parts.append((base / rel).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            raise Refused(f"{rel} of the add-on cannot be read.") from None
    text = "\n\n".join(p.strip() for p in parts)
    if len(text.encode()) > MAX_SKILL:
        raise Refused("The add-on's instructions for helpers are too long (at most 32 KB).")
    return text


def _version_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def check_folder(folder: Path) -> dict:
    """Read an outside add-on's folder without running it: its manifest (the same checks as every add-on) plus
    the rules for an add-on from a link. Returns the manifest."""
    try:
        m = addons.folder_manifest(folder)
    except Refused as e:
        raise Refused(f"This add-on cannot be added: {str(e).removeprefix('Refused: ')}") from None
    name = m["name"]
    if name in addons.SHIPPED_ADDONS or name in addons.CORE_ADDONS or name == "orch":
        raise Refused(f"'{name}' is the name of an add-on of orch. An add-on from a link needs its own name.")
    if m.get("event_formats"):
        raise Refused(
            "An add-on from a link cannot read helper events (event_formats): that runs inside orch."
        )
    if m["dir"].name != m["run"]:
        raise Refused(f'The add-on\'s run = "{m["run"]}" must be the folder its orch-addon.toml is in.')
    need = m.get("min_orch")
    if need and _version_tuple(addons._orch_version()) < _version_tuple(need):
        raise Refused(f"This add-on needs a newer orch (version {need} or later). Update orch first.")
    m["helper_text"] = _helper_text(m)
    return m


# ---------------------------------------------------------------- the card


def card(m: dict, where: dict, commit: str, digest: str, packages: list[dict]) -> dict:
    """What the person sees before the yes (CLI text and the dashboard card)."""
    adds = [f"The command: orch {m['name']}"]
    if m.get("dashboard"):
        adds.append(f"A page in the dashboard: {m['dashboard']['label']}")
    if "ticket_ext" in m or m.get("ticket_fields"):
        adds.append("Its own data on tickets")
    if m.get("background"):
        adds.append("A program that keeps running in the background")
    if m.get("page"):
        adds.append("Its own web page on this computer")
    if m.get("runs_agents"):
        adds.append("It starts helpers")
    return {
        "name": m["name"],
        "title": addons.display_title(m["name"]) if m.get("dashboard") is None else m["dashboard"]["label"],
        "version": m["version"],
        "description": m["description"],
        "from": where["label"],
        "link": where["link"],
        "ref": where.get("ref"),
        "commit": commit,
        "short": commit[:12],
        "hash": digest,
        "checked_by_orch": False,
        "adds": adds,
        "helper_text": m["helper_text"],
        "permissions": {k: list(m.get("permissions", {}).get(k, [])) for k in PERMISSION_KINDS},
        "packages": [{"name": p["name"], "version": p["version"]} for p in packages],
        "warning": NOT_CHECKED,
    }


def _first_line(text: str) -> str:
    """The skill's description (its front matter), else its first plain line."""
    lines = text.strip().splitlines()
    if lines[:1] == ["---"]:
        end = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), 0)
        for ln in lines[1:end]:
            if ln.startswith("description:"):
                return ln.split(":", 1)[1].strip().strip("\"'")[:160]
        lines = lines[end + 1 :]
    return next((ln.strip("# ").strip() for ln in lines if ln.strip()), "")[:160]


def card_text(c: dict, changes: dict | None = None) -> str:
    lines = [f"{c['name']} {c['version']}: {c['description']}"]
    lines.append(f"From {c['from']}, not checked by orch. Version {c['short']}.")
    lines.append(NOT_CHECKED)
    lines.append("Adds: " + "; ".join(c["adds"]))
    perms = c["permissions"]
    new = (changes or {}).get("new_permissions", {})
    said = []
    for k in PERMISSION_KINDS:
        items = [f"{x} (NEW)" if x in new.get(k, []) else x for x in perms[k]]
        if items:
            said.append(f"{PERMISSION_WORDS[k]} {', '.join(items)}")
    lines.append(
        "The author says it uses: " + ("; ".join(said) if said else "nothing outside its own folder")
    )
    pk = c["packages"]
    lines.append("Packages: " + (", ".join(f"{p['name']} {p['version']}" for p in pk) if pk else "none"))
    lines.append(f"Adds instructions for every helper: {_first_line(c['helper_text'])}")
    if changes:
        lines.append("")
        word = "Going back" if c.get("going_back") else "Update"
        lines.append(
            f"{word}: version {changes['from_version']} -> {c['version']}, "
            f"{changes['from_short']} -> {c['short']}."
        )
        for line in changes["lines"]:
            lines.append(f"  {line}")
    return "\n".join(lines)


def changes(old: dict, new: dict) -> dict:
    """What an update changes, in plain lines, with every new permission marked."""
    new_perm = {
        k: [x for x in new["permissions"][k] if x not in old["permissions"][k]] for k in PERMISSION_KINDS
    }
    gone_perm = {
        k: [x for x in old["permissions"][k] if x not in new["permissions"][k]] for k in PERMISSION_KINDS
    }
    lines = []
    for k in PERMISSION_KINDS:
        for x in new_perm[k]:
            lines.append(f"NEW permission: {PERMISSION_WORDS[k]} {x}")
        for x in gone_perm[k]:
            lines.append(f"No longer: {PERMISSION_WORDS[k]} {x}")
    was = {p["name"]: p["version"] for p in old["packages"]}
    now = {p["name"]: p["version"] for p in new["packages"]}
    for n in sorted(set(was) | set(now)):
        if n not in was:
            lines.append(f"New package: {n} {now[n]}")
        elif n not in now:
            lines.append(f"Package removed: {n}")
        elif was[n] != now[n]:
            lines.append(f"Package {n}: {was[n]} -> {now[n]}")
    if old["helper_text"] != new["helper_text"]:
        lines.append("The instructions for helpers changed")
    for a in new["adds"]:
        if a not in old["adds"]:
            lines.append(f"Now adds: {a}")
    return {
        "from_version": old["version"],
        "from_short": old["short"],
        "new_permissions": {k: v for k, v in new_perm.items() if v},
        "removed_permissions": {k: v for k, v in gone_perm.items() if v},
        "helper_text_changed": old["helper_text"] != new["helper_text"],
        "lines": lines or ["Only its code changed"],
    }


def _confirm(text: str, yes: bool, again: str) -> None:
    if yes:
        print(text)
        return
    if not term.is_terminal(sys.stdin):
        err = Refused(f"{text}\n\nTo go on, run it again with --yes ({again}).")
        err.confirm = True
        raise err
    sys.stderr.write(text + "\nGo on? [y/N] ")
    sys.stderr.flush()
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise Refused("Not confirmed. Nothing was changed.")


# ---------------------------------------------------------------- the environment


def envs_dir(name: str) -> Path:
    return addons.home() / ENVS / name


def env_python(env: Path) -> Path:
    return env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _site_packages(env: Path) -> Path:
    found = (
        [env / "Lib" / "site-packages"]
        if os.name == "nt"
        else sorted((env / "lib").glob("python*/site-packages"))
    )
    for p in found:
        if p.is_dir():
            return p
    raise Refused("orch could not set up the add-on's Python environment.")


def _code_folder(snapshot: Path, m_dir_rel: str) -> Path:
    """The folder that holds the add-on's package inside the copy (src/ for the usual layout)."""
    pkg = snapshot / m_dir_rel
    return pkg.parent


def _uv_env() -> dict[str, str]:
    """uv runs with none of the person's or the add-on's uv / pip settings."""
    e = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "PIP_", "VIRTUAL_ENV", "CONDA"))}
    if os.environ.get("UV_CACHE_DIR"):
        e["UV_CACHE_DIR"] = os.environ["UV_CACHE_DIR"]
    if os.environ.get("UV_PYTHON_INSTALL_DIR"):
        e["UV_PYTHON_INSTALL_DIR"] = os.environ["UV_PYTHON_INSTALL_DIR"]
    return e


def _uv(args: list[str], cwd: Path) -> None:
    uv = addons._which_uv()
    if not uv:
        raise Refused("uv is not installed. Run the orch install script first.")
    r = subprocess.run([uv, *args], cwd=cwd, env=_uv_env(), text=True, capture_output=True)
    if r.returncode != 0:
        raise Refused(
            f"The add-on's packages could not be installed: {(r.stderr or r.stdout).strip()[-400:]}"
        )


def build_env(
    name: str, commit: str, digest: str, snapshot: Path, code_rel: str, packages: list[dict]
) -> Path:
    """The add-on's own environment, made in a temp folder and renamed when complete. Reused when one for this
    commit and content exists already."""
    top = envs_dir(name)
    top.mkdir(parents=True, exist_ok=True)
    final = top / f"{commit[:12]}-{digest[:8]}"
    if env_ok(final, digest):
        return final
    if final.exists():
        shutil.rmtree(final, ignore_errors=True)
    tmp = top / f".tmp-{secrets.token_hex(6)}"
    try:
        _uv(["venv", "--no-config", "--quiet", "--relocatable", *addons._same_python(), str(tmp)], top)
        if packages:
            req = top / f".req-{secrets.token_hex(6)}.txt"
            req.write_text(requirements(packages), encoding="utf-8")
            try:
                _uv(
                    [
                        "pip", "install", "--no-config", "--quiet", "--python", str(env_python(tmp)),
                        "--require-hashes", "--only-binary", ":all:", "--no-deps", "--index-url", PYPI,
                        "-r", str(req),
                    ],
                    top,
                )  # fmt: skip
            finally:
                req.unlink(missing_ok=True)
        code = str(_code_folder(snapshot, code_rel).resolve())
        if "\n" in code or "\r" in code or code.lstrip().startswith("import"):
            raise Refused("The add-on's folder name cannot be used.")
        (_site_packages(tmp) / f"orch-addon-{name}.pth").write_text(code + "\n", encoding="utf-8")
        (tmp / ENV_MARK).write_text(
            json.dumps({"name": name, "commit": commit, "hash": digest}), encoding="utf-8"
        )
        os.replace(tmp, final)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    return final


def env_ok(env: Path, digest: str) -> bool:
    try:
        mark = json.loads((env / ENV_MARK).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(mark, dict) and mark.get("hash") == digest and env_python(env).exists()


def env_in_place(name: str, env: str) -> bool:
    """An env path from the add-on list is used only when it is exactly <home>/addon-envs/<name>/<id>, with
    no link on the way (a crafted list must never point orch at another Python)."""
    p = Path(env)
    want = envs_dir(name)
    return (
        p.is_absolute()
        and p.parent == want
        and ENV_DIR_RE.fullmatch(p.name) is not None
        and not p.is_symlink()
        and not want.is_symlink()
        and os.path.normcase(os.path.realpath(p))
        == os.path.normcase(os.path.join(os.path.realpath(want), p.name))
    )


def _drop_envs(name: str, keep: set[str]) -> None:
    top = envs_dir(name)
    if not top.is_dir():
        return
    for p in top.iterdir():
        if str(p) not in keep and (ENV_DIR_RE.fullmatch(p.name) or p.name.startswith(".tmp-")):
            shutil.rmtree(p, ignore_errors=True)


def clean_env(env: dict[str, str]) -> dict[str, str]:
    """The environment an outside add-on runs with: only the variables in KEEP_ENV (and LC_*)."""
    keep = {k.upper() for k in KEEP_ENV}
    out = {k: v for k, v in env.items() if k.upper() in keep or k.upper().startswith("LC_")}
    for k in [k for k in out if k.upper().endswith("_PROXY") and "@" in out[k]]:
        del out[k]  # a proxy address with a user name and password stays with orch
    out["PYTHONIOENCODING"] = "utf-8"
    out["PYTHONDONTWRITEBYTECODE"] = "1"
    out["PYTHONNOUSERSITE"] = "1"
    return out


# ---------------------------------------------------------------- add, update, back


def _entry(name: str) -> dict | None:
    return next((e for e in addons.registry(ships_check=False) if e["name"] == name), None)


def manifest_of(e: dict) -> dict | None:
    """The manifest of a git entry of the add-on list, with `python` and `outside`; None when its copy or
    environment is not where and what orch put there."""
    git, env = e.get("git"), e.get("env")
    if not isinstance(git, dict) or not isinstance(env, str) or not isinstance(e.get("hash"), str):
        return None
    if not env_in_place(e["name"], env) or not addonsnap.is_allowed(Path(e["source"]), e["hash"]):
        return None
    try:
        m = addons.folder_manifest(Path(e["source"]))
    except Refused:
        return None
    if m["name"] != e["name"] or m.get("event_formats"):
        return None
    m["python"] = str(env_python(Path(env)))
    m["outside"] = {
        "from": git.get("label", ""),
        "commit": git.get("commit", ""),
        "link": git.get("link", ""),
    }
    return m


def _pinned(commit: str | None) -> str | None:
    if commit is not None and not SHA_RE.fullmatch(commit):
        raise Refused("--commit is a full commit id.")
    return commit


def preview(link_spec: str, commit: str | None = None) -> dict:
    """The card for a link (at `commit` when given, else what its branch or tag has now). Installs nothing."""
    where = parse(link_spec)
    with fetched(where["link"], where["ref"], _pinned(commit)) as (repo, commit):
        folder = find_addon(repo, where["name"])
        m = check_folder(folder)
        packages = read_lock(folder)
        digest = addonsnap.tree_hash(addonsnap.read_tree(folder))
        c = card(m, where, commit, digest, packages)
    old = _entry(c["name"])
    if old and old.get("git"):
        c["installed"] = {"commit": old["git"].get("commit"), "from": old["git"].get("label")}
        with contextlib.suppress(Refused):
            prev = _card_of_entry(old)
            if prev:
                c["changes"] = changes(prev, c)
    return c


def _card_of_entry(e: dict) -> dict | None:
    """The card of what is installed now (read from its copy), to compare an update with."""
    m = manifest_of(e)
    if m is None:
        return None
    m["helper_text"] = _helper_text(m)
    packages = read_lock(Path(e["source"]))
    return card(m, e["git"], e["git"]["commit"], e["hash"], packages)


def _person_only() -> None:
    """ORCH-5172: which code from a link runs as the person, on the whole computer, is their choice."""
    from orch import addonown

    if addonown.helper_here():
        raise Refused(
            "Only a person adds, updates or rolls back an add-on from a link. Ask them: Settings, Add-ons "
            "(or put a card on your ticket with orch ask)."
        )


def add(
    root: Path,
    link_spec: str,
    yes: bool = False,
    expect: str | None = None,
    update: bool = False,
    commit: str | None = None,
) -> dict:
    """Fetch, read, show the card and on yes install and turn the add-on on in this workspace. `commit`:
    exactly that version (the one a card showed); the link's branch or tag stays the one updates follow."""
    _person_only()
    where = parse(link_spec)
    with fetched(where["link"], where["ref"], _pinned(commit)) as (repo, commit):
        folder = find_addon(repo, where["name"])
        m = check_folder(folder)
        packages = read_lock(folder)
        snap = addonsnap.snapshot(root, folder)
        c = card(m, where, commit, snap["hash"], packages)
    name = c["name"]
    if where["name"] and where["name"] != name:
        raise Refused(f"The add-on at that link is called {name}, not {where['name']}.")
    old = _entry(name)
    if old is not None and not old.get("git"):
        raise Refused(
            f"An add-on named {name} is already on this computer. "
            f"Remove it first: orch addon uninstall {name}"
        )
    if old is not None and old["git"].get("link") != where["link"]:
        raise Refused(
            f"{name} is already added from another link ({old['git'].get('link')}). "
            f"Remove it first: orch addon uninstall {name}"
        )
    if expect is not None and expect != snap["hash"]:
        raise Refused("This add-on changed since you read its card. Read it again.")
    diff = None
    if old is not None and old.get("hash") != snap["hash"]:
        if not update:
            raise Refused(f"{name} is already added. Update it: orch addon update {name}")
        prev = _card_of_entry(old)
        diff = changes(prev, c) if prev else None
    if old is None and update:
        raise Refused(f"{name} is not added on this computer.")
    _confirm(card_text(c, diff), yes, f"orch addon {'update ' + name if update else 'add ' + link_spec}")
    addonsnap.allow(addons.guarded_home_of(root), snap["hash"])
    code_rel = str(m["dir"].relative_to(folder))
    env = build_env(name, commit, snap["hash"], Path(snap["snapshot"]), code_rel, packages)
    entry = {
        "name": name,
        "source": snap["snapshot"],
        "version": m["version"],
        "approved": True,
        "hash": snap["hash"],
        "folder": where["label"],
        "git": {"link": where["link"], "ref": where["ref"], "commit": commit, "label": where["label"]},
        "env": str(env),
    }
    if old is not None and old.get("hash") != snap["hash"]:
        entry["previous"] = {k: old[k] for k in ("source", "version", "hash", "git", "env") if k in old}
    elif old is not None and "previous" in old:
        entry["previous"] = old["previous"]
    _save(root, entry, replaced=old is not None and old.get("hash") != snap["hash"])
    c["updated"] = bool(diff is not None or (old is not None and old.get("hash") != snap["hash"]))
    if diff:
        c["changes"] = diff
    return c


def _save(root: Path, entry: dict, replaced: bool = False) -> None:
    """Write the entry, record this person's yes for this workspace and turn it on here. `replaced`: its code
    changed (an update, Go back), so where it runs in the background it is restarted: `start` alone leaves a
    running process as it is, on the old code."""
    name = entry["name"]
    reg = [e for e in addons.registry(ships_check=False) if e["name"] != name] + [entry]
    addons._save_registry(reg)
    keep = {entry["env"]} | (
        {entry["previous"]["env"]} if isinstance(entry.get("previous", {}).get("env"), str) else set()
    )
    _drop_envs(name, keep)
    addons.record_consent(root, name)
    addons._activate(root, name)
    a = addons.listed(root)
    if name in a:
        a[name]["source"] = {
            "git": entry["git"]["link"],
            "commit": entry["git"]["commit"],
            "from": entry["git"]["label"],
        }
        if entry["git"].get("ref"):
            a[name]["source"]["ref"] = entry["git"]["ref"]
        addons._save_active(root, a)
    from orch import services

    runs = {e["workspace"] for e in services.running() if e["addon"] == name}
    lines = addons._restart_updated(root, only={name}) if replaced and runs else []
    if not replaced or str(root.resolve()) not in runs:
        lines += addons._start_added(root, [name])
    for line in lines:
        print(line)


def back(root: Path, name: str, yes: bool = False) -> dict:
    """Go back to the version before the last update (its copy and environment were kept)."""
    _person_only()
    e = _entry(name)
    if e is None or not e.get("git"):
        raise Refused(f"{name} is not an add-on from a link on this computer.")
    prev = e.get("previous")
    if not isinstance(prev, dict) or not isinstance(prev.get("env"), str):
        raise Refused(f"{name} has no earlier version to go back to.")
    cand = {"name": name, **prev}
    if not addonsnap.verify(Path(prev["source"]), prev["hash"]) or not env_in_place(name, prev["env"]):
        raise Refused(
            f"The earlier version of {name} was changed on this computer. Add it again from its link."
        )
    if not env_ok(Path(prev["env"]), prev["hash"]):
        raise Refused(f"The earlier version of {name} is no longer complete. Add it again from its link.")
    old_card = _card_of_entry(e)
    back_card = _card_of_entry({**cand, "approved": True})
    if back_card is None:
        raise Refused(f"The earlier version of {name} cannot be read. Add it again from its link.")
    diff = changes(old_card, back_card) if old_card else None
    back_card["going_back"] = True
    _confirm(card_text(back_card, diff), yes, f"orch addon back {name}")
    entry = {
        "name": name,
        "source": prev["source"],
        "version": prev["version"],
        "approved": True,
        "hash": prev["hash"],
        "folder": prev["git"]["label"],
        "git": prev["git"],
        "env": prev["env"],
        "previous": {k: e[k] for k in ("source", "version", "hash", "git", "env") if k in e},
    }
    _save(root, entry, replaced=True)
    back_card["went_back"] = True
    return back_card


def outdated(root: Path) -> list[dict]:
    """Every add-on from a link with a newer commit at its link (git ls-remote: nothing fetched, no code)."""
    out = []
    for e in addons.registry(ships_check=False):
        g = e.get("git")
        if not isinstance(g, dict) or not isinstance(g.get("link"), str):
            continue
        rc, head, _ = safegit.addon_remote_head(g["link"], g.get("ref"), _fetch_dir())
        row = {"name": e["name"], "from": g.get("label"), "commit": g.get("commit", "")[:12]}
        if rc != 0:
            row["error"] = "orch could not reach its link"
        elif head != g.get("commit"):
            row["new_commit"] = head[:12]
        else:
            continue
        out.append(row)
    return out


def update_spec(name: str) -> str:
    e = _entry(name)
    if e is None or not isinstance(e.get("git"), dict):
        raise Refused(f"{name} is not an add-on from a link on this computer.")
    g = e["git"]
    return spec(g["link"], name, g.get("ref"))


def remove_files(name: str, e: dict) -> None:
    """After uninstall: its environments (current and previous) go, by their recorded paths."""
    for env in (e.get("env"), (e.get("previous") or {}).get("env")):
        if isinstance(env, str) and env_in_place(name, env):
            shutil.rmtree(env, ignore_errors=True)
    with contextlib.suppress(OSError):
        envs_dir(name).rmdir()


def uninstall(root: Path, name: str) -> None:
    e = _entry(name)
    if e is None or not e.get("git"):
        raise Refused(f"{name} is not an add-on from a link on this computer.")
    if name in addons.active(root):
        raise Refused(f"The {name} add-on is turned on here. Turn it off first: orch addon remove {name}")
    addons._save_registry([x for x in addons.registry(ships_check=False) if x["name"] != name])
    remove_files(name, e)


def listed_source(root: Path, name: str) -> tuple[str, str] | None:
    """A teammate's `.orch/addons.json` says this add-on comes from a link (and which commit): the spec to
    add exactly that, or None."""
    src = addons.listed(root).get(name, {}).get("source")
    if (
        not isinstance(src, dict)
        or not isinstance(src.get("git"), str)
        or not isinstance(src.get("commit"), str)
    ):
        return None
    if not SHA_RE.fullmatch(src["commit"]):
        return None
    ref = src.get("ref") if isinstance(src.get("ref"), str) and REF_RE.fullmatch(src["ref"]) else None
    try:
        parse(src["git"])
    except Refused:
        return None
    return spec(src["git"], name, ref), src["commit"]
