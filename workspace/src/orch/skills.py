"""Skill folders and the orch block: kept under .orch/harness/ and linked from where agents look (harness.py)."""
# ruff: noqa: E501

from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

from orch import harness, skillstatus
from orch.errors import Refused

BLOCK_FILE = "AGENTS-block.md"
BLOCK_FILES = (BLOCK_FILE, "agents-block.md")  # add-ons may ship either spelling
GITIGNORE_LINES = [
    ".orch/.local-id",
    ".orch/secrets/",
    ".orch/inbox/",
    ".orch/inbox-seen.json",
    ".orch/addons/",
    ".orch/run/",
    ".orch/tickets/*/evidence/",
]
OFF_FILE = Path(".orch") / "skills-off.json"  # orch.skills-off/1, written by the Skills page's Turn off
ALWAYS_ON = frozenset({"orch"})  # the core skill: helpers cannot work tickets without it


def off_names(root: Path) -> frozenset[str]:
    """Skill names orch does not link in this workspace (orch's own and the admin's shared ones). A missing,
    damaged or linked file means none: a bad file never hides a skill by accident."""
    import json

    path = Path(root) / OFF_FILE
    try:
        if harness.is_link(path) or not path.is_file() or path.stat().st_size > 64 * 1024:
            return frozenset()
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    if (
        not isinstance(doc, dict)
        or doc.get("schema") != "orch.skills-off/1"
        or not isinstance(doc.get("skills"), list)
    ):
        return frozenset()
    return (
        frozenset(n for n in doc["skills"] if isinstance(n, str) and harness.safe_skill_name(n)) - ALWAYS_ON
    )


# orch.skills-removed/1, written by the Skills page's Remove from here
REMOVED_FILE = Path(".orch") / "skills-removed.json"


def removed_shared(root: Path) -> dict[str, int]:
    """Shared skills a person removed from this workspace: {name: the admin's version when it was removed}.
    `orch relay refresh` does not bring them back. A missing, damaged or linked file means none."""
    import json

    path = Path(root) / REMOVED_FILE
    try:
        if harness.is_link(path) or not path.is_file() or path.stat().st_size > 64 * 1024:
            return {}
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict) or doc.get("schema") != "orch.skills-removed/1":
        return {}
    got = doc.get("skills")
    if not isinstance(got, dict):
        return {}
    return {
        n: v if isinstance(v, int) and not isinstance(v, bool) else 0
        for n, v in got.items()
        if isinstance(n, str) and harness.safe_skill_name(n)
    }


def _unlink_ours(root: Path, where: str, name: str, target: Path) -> None:
    """Remove <where>/<name> when it is orch's: a link to `target`, or orch's copy of it where links are not
    possible (harness.unlink_skill keeps a copy that has files of the person's). A link to somewhere else, a plain
    folder of the person's and a copy that holds an add-on's own file stay."""
    dest = root / where / name
    if harness.is_link(root / where):
        return
    if harness.is_link(dest) and not harness._same(dest, target):
        return
    if not harness.is_link(dest) and dest.is_dir() and harness._keep_files(dest):
        harness.skip_note(f"{dest} (an add-on keeps a file in it; turn the add-on off instead)")
        return  # a copy (no links here) that holds an add-on's own file, e.g. orch-relay's workspaces.json
    harness.unlink_skill(root, where, name)


def packaged_skills_dir() -> Path:
    """Wheel install: orch/skills. Editable/dev checkout: workspace/skills."""
    here = Path(__file__).resolve().parent
    for cand in (here / "skills", here.parent.parent / "skills"):
        if cand.is_dir():
            return cand
    raise FileNotFoundError("orch skills folder not found")


def check_inside(root: Path, dest: Path) -> None:
    """Refuse when .orch/harness (or dest) is a link or points outside the project."""
    inside_h = harness.harness_dir(root).absolute() in Path(os.path.abspath(dest)).parents
    harness.check_harness(root, dest if inside_h else None)
    if not harness._inside(root, dest):  # e.g. .agents/skills/<name> linked out of the project
        raise Refused(f"{dest} points outside this project; orch will not write there.")


def harness_skill(root: Path, name: str) -> Path:
    return harness.harness_dir(root) / "skills" / name


def skill_text(source: Path) -> str:
    """The skill text as installed: SKILL.md, then every topics/*.md in sorted name order.

    Lanes add their own topic files (e.g. topics/40-keys.md, 50-record.md, 60-jobs.md, 70-wrappers.md)
    instead of editing SKILL.md. Bytes are kept as they are (no newline translation).
    """
    text = (source / "SKILL.md").read_bytes()
    topics = source / "topics"
    if topics.is_dir():
        text += b"".join(p.read_bytes() for p in sorted(topics.glob("*.md")))
    return text.decode("utf-8")


def _owner_can_write(dest: Path) -> None:
    """The copy belongs to the workspace: orch installed read-only (one install for every user of a server) must
    not leave read-only files that the next install or update cannot replace."""
    for p in (dest, *dest.rglob("*")):
        if not p.is_symlink():
            mode = p.stat().st_mode
            if not mode & stat.S_IWUSR:
                os.chmod(p, mode | stat.S_IWUSR)


def install_skill(root: Path, name: str, source: Path) -> None:
    """Copy a skill folder to .orch/harness/skills/<name>/ (replaced whole, minus the block file); the
    links come from apply_agent_files. Files an add-on wrote into the folder (relay's workspaces.json) stay."""
    dest = harness_skill(root, name)
    check_inside(root, dest)
    keep = {}
    source_names = {p.name for p in source.iterdir()}
    if dest.is_dir():
        for f in dest.iterdir():
            if f.is_file() and f.name not in source_names and not harness.is_link(f):
                keep[f.name] = f.read_bytes()
        shutil.rmtree(dest)
    shutil.copytree(source, dest, ignore=shutil.ignore_patterns(*BLOCK_FILES, "description.toml", "topics"))
    _owner_can_write(dest)
    for fn, data in keep.items():
        (dest / fn).write_bytes(data)
    if (source / "topics").is_dir():
        (dest / "SKILL.md").write_bytes(skill_text(source).encode("utf-8"))
    sk = dest / "SKILL.md"
    if sk.is_file() and not harness.is_link(sk):
        text = sk.read_bytes().decode("utf-8")
        marked = skillstatus.mark_deprecated(text)
        if marked != text:
            sk.write_bytes(marked.encode("utf-8"))


def remove_skill(root: Path, name: str) -> None:
    dest = harness_skill(root, name)
    check_inside(root, dest)
    for where in _skill_places(root):
        harness.unlink_skill(root, where, name)
    if dest.is_dir() and not harness.is_link(dest):
        shutil.rmtree(dest)


def set_block(root: Path, name: str, body: str, addon: bool = False) -> None:
    """The block of `name` (core, or an add-on with addon=True) goes to .orch/harness; AGENTS.md is not touched."""
    harness.set_block(root, name, body, addon)


def remove_block(root: Path, name: str, addon: bool = False) -> None:
    harness.remove_block(root, name, addon)


def read_block(source: Path, name: str, block_file: Path | None = None) -> str:
    if block_file is not None and block_file.is_file():
        return block_file.read_text(encoding="utf-8")
    for fn in BLOCK_FILES:
        f = source / fn
        if f.is_file():
            return f.read_text(encoding="utf-8")
    return f"## {name}\nRead `.agents/skills/{name}/SKILL.md`."


def _is_link(p: Path) -> bool:
    return harness.is_link(p)


def _unlink_dir(p: Path) -> None:
    if os.name == "nt":
        os.rmdir(p)  # removes a junction without touching its target
    else:
        p.unlink()


def _skills_link_paths() -> list[str]:
    from orch import adapters

    out = []
    for n in adapters.builtin_names():
        w = (adapters.load(n).get("files") or {}).get("skills_link")
        if w and w not in out:
            out.append(w)
    return out


def detected_agents(root: Path) -> list[str]:
    """Built-in agents this machine or folder uses: found on the PATH, running us, or chosen here."""
    from orch import adapters, config

    names = {r["name"] for r in adapters.detect(versions=False) if r["found"]}
    for n in (adapters.detect_env(os.environ), config.agent_name(root)):
        if n:
            names.add(n)
    return [n for n in adapters.builtin_names() if n in names]


def local_instruction_files(agents: list[str]) -> list[str]:
    """The local instruction files of the agents found here (init writes these)."""
    from orch import adapters

    out = []
    for n in agents:
        for fn in (adapters.load(n).get("files") or {}).get("instructions_link") or {}:
            if ".local." in fn and fn not in out:
                out.append(fn)
    return out


def _skill_places(root: Path, agents: list[str] | None = None) -> list[str]:
    """Where agents look for skills: .agents/skills always, plus the folder of every detected agent, plus the
    folder of every agent whose own folder is already in this workspace (the first part of skills_link): a dashboard or service
    started with a short PATH does not find the agent's program, yet its helpers still read that folder."""
    from orch import adapters

    out = [".agents/skills"]
    found = set(detected_agents(root) if agents is None else agents)
    for n in adapters.builtin_names():
        w = (adapters.load(n).get("files") or {}).get("skills_link")
        if not w or w in out:
            continue
        if n in found or (root / Path(w).parts[0]).is_dir():
            out.append(w)
    return out


def own_skills(root: Path) -> list[Path]:
    """The workspace's own skills: the folders in .agents/skills that hold a SKILL.md and are neither orch's (a link
    to .orch/harness, an orch copy, a harness skill's name) nor shared by the relay. Every agent that reads .agents/skills
    sees them there; an agent with its own skills folder (adapter data skills_link) gets a link to
    each (apply_agent_files). A folder that is itself a link is left out on Windows: orch never traverses a link
    there (#438)."""
    base = root / ".agents" / "skills"
    if not base.is_dir() or harness.is_link(base):
        return []
    taken = set(_harness_skill_names(root))
    hs = harness.harness_dir(root) / "skills"
    try:
        hs_real = hs.resolve()
        kids = sorted(base.iterdir())
    except OSError:
        return []
    out = []
    for p in kids:
        name = p.name
        if name in taken or name.startswith(".") or not harness.safe_skill_name(name):
            continue
        try:
            if harness.is_link(p):
                if os.name == "nt" or hs_real in p.resolve().parents:
                    continue
            if (
                not (p / "SKILL.md").is_file()
                or (p / ".orch-shared").exists()
                or (p / harness.COPY_MARK).exists()
            ):
                continue
        except OSError:
            continue
        out.append(p)
    return out


def _free_for_link(dest: Path, target: Path, root: Path) -> bool:
    """True when orch may put (or refresh) its link to `target` at `dest`: nothing there yet, orch's own link or copy,
    or an empty folder. A folder, file or link of the person's stays as it is (the agent reads that one)."""
    if harness.is_link(dest):
        return harness._same(dest, target) or harness._own_junction(dest, target)
    if not dest.exists():
        return True
    if not dest.is_dir():
        return False
    if (dest / harness.COPY_MARK).is_file():
        return harness._is_ours_copy(dest, root)
    return harness._empty_tree(dest)


def _link_own(root: Path, work: Path, where: str, src: Path) -> None:
    """<work>/<where>/<name> -> src, unless the person keeps something of their own there. On Windows (no links)
    it is an orch copy, refreshed each time (harness.link_skill)."""
    dest = work / where / src.name
    if harness.is_link(work / where) or not _free_for_link(dest, src, work):
        return
    harness.link_skill(work, where, src.name, src)


def _drop_stale_own(work: Path, where: str, keep: set[str]) -> None:
    """Remove orch's links (and copies) in <work>/<where> that point at a workspace skill that is gone: deleted,
    renamed, or now an orch or shared skill. A link of the person's and a folder with their files stay."""
    parent = work / where
    if not parent.is_dir() or harness.is_link(parent) or not harness._inside(work, parent):
        return  # a linked agent folder on the way (it points elsewhere): nothing outside is listed or removed
    try:
        kids = list(parent.iterdir())
    except OSError:
        return
    for dest in kids:
        if dest.name in keep or not harness.safe_skill_name(dest.name):
            continue
        if dest.is_symlink():
            try:
                raw = os.readlink(dest)
            except OSError:
                continue
            want = os.path.relpath(work / ".agents" / "skills" / dest.name, parent)
            if (
                Path(raw) == Path(want)
                and not (work / ".agents" / "skills" / dest.name / "SKILL.md").is_file()
            ):
                dest.unlink()
        elif (
            not harness.is_link(dest)
            and (dest / harness.COPY_MARK).is_file()
            and not (work / ".agents" / "skills" / dest.name / "SKILL.md").is_file()
            and harness._is_ours_copy(dest, work)
        ):
            shutil.rmtree(dest)  # Windows: orch's unchanged copy of a skill that is gone


def apply_agent_files(root: Path) -> list[str]:
    """Make the harness visible: link every skill in .orch/harness/skills from the places agents look,
    write the local instruction file of each detected agent, list all of it in .git/info/exclude.
    Nothing here is a tracked file. Returns the labels of the agents it prepared files for."""
    from orch import adapters

    places = _skill_places(root)
    harness.protect_local(root, _exclude_lines(root))  # first, so a refused link cannot leave secrets visible
    sk = harness.harness_dir(root) / "skills"
    off = off_names(root)
    names = [n for n in _harness_skill_names(root) if n not in off]
    refused = None  # one refused link must not stop the others or the local instruction file
    for where in places:
        for n in sorted(off):  # turned off on the Skills page: orch's own link goes, the skill files stay
            _unlink_ours(root, where, n, sk / n)
        for n in names:
            harness.check_harness(root, sk / n)
            if skillstatus.hidden_reason(sk / n):  # retired, or not for this system: not offered, files stay
                _unlink_ours(root, where, n, sk / n)
                continue
            try:
                harness.link_skill(root, where, n)
            except Refused as e:
                refused = refused or e
    for sh in _shared_skills(root):  # skills the relay delivered (not orch*): visible to every detected agent
        for where in places[1:]:
            if sh.name in off or skillstatus.hidden_reason(sh):
                _unlink_ours(root, where, sh.name, sh)
                continue
            try:
                harness.link_skill(root, where, sh.name, sh)
            except Refused as e:
                refused = refused or e
    own = [p for p in own_skills(root) if p.name not in off]
    keep = {*_harness_skill_names(root), *(sh.name for sh in _shared_skills(root)), *(p.name for p in own)}
    for where in places[1:]:  # the workspace's own skills reach agents with a skills folder of their own
        _drop_stale_own(root, where, keep)
        for p in own:
            try:
                _link_own(root, root, where, p)
            except Refused as e:
                refused = refused or e
    harness.sync_copies(root, places, skip=off)
    done, local = [], []
    for n in detected_agents(root):
        a = adapters.load(n)
        f = a.get("files") or {}
        for fn, line in (f.get("instructions_link") or {}).items():
            if harness.write_local_file(root, fn, line):
                local.append(fn)
        if f.get("skills_link") or f.get("instructions_link"):
            done.append(a["label"])
    if refused:
        raise refused
    return done


def apply_copy_files(root: Path, work: Path, linked: set[str] | frozenset = frozenset()) -> None:
    """apply_agent_files for a separate copy of the project (git worktree) at `work`: the same skill links and
    local instruction files, but the links point at the WORKSPACE's harness (the copy has no .orch/harness) and
    the instruction file imports the copy's own .orch-harness/AGENTS.orch.md (written from the workspace's). The excludes live in the shared .git/info/exclude of the
    repository, already written for the workspace. One refused link does not stop the others. `linked`: top-level
    names in `work` that orch made links to the workspace's own entries (a copy of several projects): the skills
    there are the workspace's, nothing is written through them."""
    from orch import adapters

    sk = harness.harness_dir(root) / "skills"
    off = off_names(root)  # the workspace's Turn off holds in its copies too
    refused = None

    def plain(rel: str) -> bool:
        """Nothing on the way from `work` to work/rel is a link: a copy holds BRANCH content, and a committed
        link (a local instruction file or skills folder pointing elsewhere) must not make orch write outside it."""
        p = work
        for part in Path(rel).parts:
            p = p / part
            if harness.is_link(p):
                return False
        return True

    def via_link(rel: str) -> bool:
        return Path(rel).parts[0] in linked

    for where in _skill_places(root):
        if via_link(where):
            continue
        if not plain(where):
            refused = refused or Refused(f"{work / where} is a link; orch will not write through it.")
            continue
        for n in _harness_skill_names(root):
            harness.check_harness(root, sk / n)
            if n in off or skillstatus.hidden_reason(sk / n):
                _unlink_ours(work, where, n, sk / n)
                continue
            if harness.is_link(work / where / n) and not harness._same(work / where / n, sk / n):
                refused = refused or Refused(f"{work / where / n} is a link to somewhere else.")
                continue
            try:
                harness.link_skill(work, where, n, sk / n)
            except Refused as e:
                refused = refused or e
    for sh in _shared_skills(root):
        for where in _skill_places(root)[1:]:
            if via_link(where) or not plain(where):
                continue
            if sh.name in off or skillstatus.hidden_reason(sh):
                _unlink_ours(work, where, sh.name, sh)
                continue
            try:
                harness.link_skill(work, where, sh.name, sh)
            except Refused as e:
                refused = refused or e
    own = [p for p in own_skills(root) if p.name not in off]
    keep = {*_harness_skill_names(root), *(sh.name for sh in _shared_skills(root)), *(p.name for p in own)}
    for where in _skill_places(root)[1:]:
        if via_link(where) or not plain(where):
            continue
        _drop_stale_own(work, where, keep)
        for p in own:
            mine = work / ".agents" / "skills" / p.name  # the copy's own (committed) folder first
            src = mine if not harness.is_link(mine) and (mine / "SKILL.md").is_file() else p
            try:
                _link_own(root, work, where, src)
            except Refused as e:
                refused = refused or e
    for n in detected_agents(root):
        for fn, line in ((adapters.load(n).get("files") or {}).get("instructions_link") or {}).items():
            if via_link(fn):
                continue
            if plain(fn):
                harness.write_local_file(work, fn, line, harness_root=root)
            else:
                refused = refused or Refused(f"{work / fn} is a link; orch will not write through it.")
    if refused:
        raise refused


def hidden_skills(root: Path) -> dict[str, str]:
    """{skill name: why} for the installed and shared skills orch does not offer here (retired, wrong system)."""
    out = {}
    sk = harness.harness_dir(root) / "skills"
    for n in _harness_skill_names(root):
        why = skillstatus.hidden_reason(sk / n)
        if why:
            out[n] = why
    for sh in _shared_skills(root):
        why = skillstatus.hidden_reason(sh)
        if why:
            out[sh.name] = why
    return out


def _shared_skills(root: Path, removed_too: bool = False) -> list[Path]:
    """The relay's skill folders. One the person removed is left out (its delete may have stopped halfway on a
    locked file) unless removed_too: then gitignore still covers what is left of it."""
    base = root / ".agents" / "skills"
    if not base.is_dir() or harness.is_link(base):
        return []
    gone = set() if removed_too else set(removed_shared(root))
    out = []
    for p in sorted(base.iterdir()):
        if p.name in gone:
            continue
        if not harness.is_link(p) and p.is_dir() and (p / ".orch-shared").exists():
            if harness.safe_skill_name(p.name):
                out.append(p)
            else:
                harness.skip_note(f"the shared skill folder {p.name!r}")
    return out


def _harness_skill_names(root: Path) -> list[str]:
    sk = harness.harness_dir(root) / "skills"
    names = sorted(p.name for p in sk.iterdir() if p.is_dir()) if sk.is_dir() else []
    ok = [n for n in names if harness.safe_skill_name(n)]
    for n in names:
        if n not in ok:
            harness.skip_note(f"the skill folder {n!r}")
    return ok


def _exclude_lines(root: Path) -> list[str]:
    """Root-relative patterns of the links and local instruction files orch makes here."""
    from orch import adapters

    names = [harness.glob_escape(n) for n in _harness_skill_names(root)]
    lines = [
        f".agents/skills/{n}" for n in names
    ]  # exact names: a user's own `orchestrator` skill stays visible
    for n in detected_agents(root):
        f = adapters.load(n).get("files") or {}
        lines += [fn for fn in (f.get("instructions_link") or {}) if ".local." in fn]
    own = [harness.glob_escape(p.name) for p in own_skills(root)]
    for w in _skill_places(root)[1:]:
        lines += [f"{w}/{s}" for s in [*names, *own]]
    for sh in _shared_skills(root, removed_too=True):
        en = harness.glob_escape(sh.name)
        lines += [f".agents/skills/{en}/", *[f"{w}/{en}" for w in _skill_places(root)[1:]]]
    lines.append(f"{harness.COPY_HARNESS}/")  # a copy's own AGENTS.orch.md (apply_copy_files)
    return list(dict.fromkeys(lines))


def missing_links(root: Path, agents: list[str] | None = None) -> list[str]:
    """Skills that are on here but that an agent does not see: 'where/name' for each place an agent reads skills
    from (orch skill list shows them as on). Read only; `orch init` (or `orch update`) puts them in."""
    off = off_names(root)
    sk = harness.harness_dir(root) / "skills"
    places = _skill_places(root, agents)
    orch_own = [
        n for n in _harness_skill_names(root) if n not in off and not skillstatus.hidden_reason(sk / n)
    ]
    shared = [
        sh.name for sh in _shared_skills(root) if sh.name not in off and not skillstatus.hidden_reason(sh)
    ]
    own = [p.name for p in own_skills(root) if p.name not in off]
    out = []
    for i, where in enumerate(places):
        if harness.is_link(root / where):
            continue  # the team links the whole folder: the agent reads what that link holds
        for n in orch_own if i == 0 else [*orch_own, *shared, *own]:
            if not (root / where / n / "SKILL.md").is_file():
                out.append(f"{where}/{n}")
    return out


def unlink_skill(root: Path, name: str) -> None:
    for where in _skill_places(root):
        harness.unlink_skill(root, where, name)


def ensure_gitignore(root: Path, also: str | None = None) -> frozenset:
    """The local-only lines (secrets, inbox, run files, ...) stay out of git: .orch/.gitignore and
    .git/info/exclude, never the team's .gitignore. Refuses when neither can be written. `also`: a private
    file about to be written (see harness.protect_local)."""
    return harness.protect_local(root, _exclude_lines(root), also)


def front_matter_name(skill_dir: Path) -> str:
    return skill_dir.name
