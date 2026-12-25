"""Skills that say what is on (SK-02/SK-03).

A skill source may hold `{{#fact}}...{{/fact}}` (shown when the fact is true) and
`{{^fact}}...{{/fact}}` (shown when it is false) sections, and `{{description}}`. Facts are booleans
only: never a name, never text another workspace wrote. `refresh_skills(root)` renders every
turned-on add-on that has such a skill and writes only what changed.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

from orch import harness, skills, skillstatus

_SEC = re.compile(r"\{\{([#^])(\w+)\}\}(.*?)\{\{/\2\}\}", re.S)
_TAG = re.compile(r"\{\{[#^/]\w+\}\}")
_STANDALONE = re.compile(r"^(\{\{[#^/]\w+\}\})\n", re.M)
DESCRIPTION_FILE = "description.toml"
MESSAGE = "Skills updated; they apply from the next agent session."


def render(text: str, facts: dict[str, bool]) -> str:
    """Sections by boolean facts. An unknown fact is an error, so a typo cannot silently hide text."""
    for name in {m.group(0)[3:-2] for m in _TAG.finditer(text)}:
        if name not in facts:
            raise ValueError(f"unknown fact in skill text: {name}")
    text = _STANDALONE.sub(r"\1", text)  # a tag alone on its line leaves no blank line
    while True:
        new = _SEC.sub(lambda m: m.group(3) if bool(facts[m.group(2)]) == (m.group(1) == "#") else "", text)
        if new == text:
            break
        text = new
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text)


def description(spec: dict, facts: dict[str, bool]) -> str:
    """The frontmatter description from description.toml: what the agent can do with what is on."""
    if "offline" in spec and not facts.get("connected", True):
        return spec["offline"]["text"]
    o = spec["online"]
    parts = [p["text"] for p in o["part"] if all(facts.get(w) for w in p["when"])]
    joined = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", or " + parts[-1]
    return f"{o['lead']} Use when you need to: {joined}. {o['not_for']}"


def description_spec(source: Path) -> dict | None:
    path = source / DESCRIPTION_FILE
    return tomllib.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def render_skill(source: Path, facts: dict[str, bool], spec: dict | None = None) -> tuple[str, str]:
    """(SKILL.md text, AGENTS block text) for a skill folder and facts."""
    body = render((source / "SKILL.md").read_text(encoding="utf-8"), facts)
    if spec is None:
        spec = description_spec(source)
    if spec is not None:
        desc = description(spec, facts)
        body = body.replace("{{description}}", desc.replace('"', "'"))
    block = ""
    for fn in skills.BLOCK_FILES:
        if (source / fn).is_file():
            block = render((source / fn).read_text(encoding="utf-8"), facts)
            break
    return body, block


def render_topics(source: Path, facts: dict[str, bool]) -> dict[str, str]:
    """{file name: text} of the skill's topics/*.md pages. A page whose feature is off renders empty and is
    left out, so nothing tells a helper about it."""
    out = {}
    for p in sorted((source / skills.TOPICS).glob("*.md")):
        text = render(p.read_text(encoding="utf-8"), facts)
        if text.strip():
            out[p.name] = text
    return out


# ---------------------------------------------------------------- facts from what the workspace has


def _json(path: Path) -> dict:
    from orch import net

    d = net.read_json(path, {})
    return d if isinstance(d, dict) else {}


def _connected(root: Path, service: str) -> dict | None:
    cfg = _json(root / ".orch" / "secrets" / f"{service}.json")
    return cfg if {"url", "workspace", "token"} <= cfg.keys() else None


def facts_for(root: Path, skill: str, spec: dict) -> dict[str, bool]:
    if skill == "orch-relay":
        ws = _json(root / ".agents" / "skills" / "orch-relay" / "workspaces.json")
        can = [w.get("can_send") or {} for w in ws.get("workspaces", []) if isinstance(w, dict)]
        connected = _connected(root, "relay") is not None
        return {
            "connected": connected,
            "workspaces": any(any(c.values()) for c in can),
            "files": any(c.get("files") for c in can),
            "delegate": any(c.get("delegate") for c in can),
            "start": any(c.get("start") for c in can),
            "phones": bool(ws.get("phones")),
            "webhooks": connected,
        }
    if skill == "orch-publish":
        cfg = _connected(root, "publish")
        rights = (cfg or {}).get("rights") or {}
        return {
            "connected": cfg is not None,
            **{k: bool(rights.get(k)) for k in ("files", "apps", "permanent", "public", "raw")},
        }
    services = spec.get("service_facts", {})
    if not isinstance(services, dict) or any(v not in ("relay", "publish") for v in services.values()):
        raise ValueError("service_facts in description.toml must map fact names to 'relay' or 'publish'")
    connections = {service: _connected(root, service) is not None for service in set(services.values())}
    return {fact: connections[service] for fact, service in services.items()}


def remember_rights(root: Path, who: dict) -> None:
    """Keep what the publish server allows this workspace (files, apps, permanent, public, raw) for the skill,
    the biggest file it takes (publish.file_limit) and the file formats it takes."""
    from orch import net

    p = root / ".orch" / "secrets" / "publish.json"
    cfg = _json(p)
    rights = who.get("rights") if isinstance(who, dict) else None
    new = {}
    if isinstance(rights, dict):
        new["rights"] = {k: bool(v) for k, v in rights.items()}
    mb = who.get("max_file_mb") if isinstance(who, dict) else None
    if type(mb) is int and mb > 0:
        new["max_file_mb"] = mb
    formats = who.get("file_formats") if isinstance(who, dict) else None
    if isinstance(formats, list) and all(isinstance(f, str) for f in formats):
        new["file_formats"] = formats  # publish._seal
    if cfg and any(cfg.get(k) != v for k, v in new.items()):
        net.write_json(p, {**cfg, **new}, True)


# ---------------------------------------------------------------- the GitHub skill (a local fact)

GITHUB_SKILL = "orch-github"
_REMOTE_URL = re.compile(r'^\s*\[remote\s+"[^"\n]*"\]|^\s*url\s*=\s*(\S.*?)\s*$', re.M)


def _git_config_path(root: Path) -> Path | None:
    """The config file of the workspace root's repository, read as text (no git program is run). A `.git` file
    (a worktree or submodule) points at its git folder; a worktree shares the config of its common folder."""
    g = root / ".git"
    try:
        if g.is_file():
            first = g.read_text(encoding="utf-8", errors="replace").splitlines()[0]
            if not first.startswith("gitdir:"):
                return None
            g = (root / first[len("gitdir:") :].strip()).resolve()
            common = g / "commondir"
            if common.is_file():
                g = (g / common.read_text(encoding="utf-8").strip()).resolve()
        return g / "config" if g.is_dir() else None
    except (OSError, IndexError, ValueError):
        return None


def has_github_remote(root: Path) -> bool:
    """True when a git remote of the workspace root points at github.com (https, ssh or git@ form)."""
    cfg = _git_config_path(root)
    if cfg is None:
        return False
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    section = False
    for line in text.splitlines():
        t = line.strip()
        if t.startswith("["):
            section = t.lower().startswith("[remote ")
        elif section and t.lower().startswith("url"):
            url = t.partition("=")[2].strip().lower()
            m = re.match(r"(?:[a-z+]+://)?(?:[^@/\s]+@)?([^/:\s]+)", url)
            if m and m.group(1) in ("github.com", "www.github.com", "ssh.github.com"):
                return True
    return False


def github_on(root: Path) -> bool:
    """The fact `github`: a github.com remote on the workspace root AND the `gh` program on PATH."""
    import shutil

    return has_github_remote(root) and shutil.which("gh") is not None


def sync_github(root: Path) -> bool:
    """Install the orch-github skill (and its AGENTS block) when the fact is true, remove both when it is not.
    Installed like the core skills (under .orch/harness, linked from .agents/skills, kept out of git by
    .git/info/exclude). Writes only on change. True if anything changed."""
    src = skills.packaged_skills_dir() / GITHUB_SKILL
    if not (src / "SKILL.md").is_file():
        return False
    dest = skills.harness_skill(root, GITHUB_SKILL)
    if github_on(root):
        body, block = render_skill(src, {})
        body = skillstatus.mark_deprecated(body)
        if (
            dest.is_dir()
            and (dest / "SKILL.md").is_file()
            and (dest / "SKILL.md").read_text(encoding="utf-8") == body
            and (harness.current_block(root, GITHUB_SKILL, False) or "").strip()
            == harness.strip_comments(block).strip()
        ):
            return False
        skills.install_skill(root, GITHUB_SKILL, src)
        _safe_write(root, dest / "SKILL.md", body)
        skills.set_block(root, GITHUB_SKILL, block)
    else:
        if not dest.is_dir() and not (harness.current_block(root, GITHUB_SKILL, False) or "").strip():
            return False
        skills.remove_skill(root, GITHUB_SKILL)
        skills.remove_block(root, GITHUB_SKILL)
    skills.apply_agent_files(root)
    return True


# ---------------------------------------------------------------- writing


def _safe_write(root: Path, dest: Path, text: str) -> None:
    """Into .orch/harness/skills only, never through a link: the file is replaced (a new file next to it,
    then rename), so a planted SKILL.md link is replaced, not followed."""
    skills.check_inside(root, dest)
    harness.write_text(dest, text, replace_link=True)


def _write_topics(root: Path, folder: Path, pages: dict[str, str]) -> bool:
    """The installed pages are exactly `pages`: changed ones written, the ones that are off now removed."""
    have = {p.name: p for p in folder.glob("*.md")} if folder.is_dir() else {}
    changed = False
    for name, text in pages.items():
        old = have.get(name)
        if old is None or harness.is_link(old) or old.read_text(encoding="utf-8") != text:
            _safe_write(root, folder / name, text)
            changed = True
    for name in have.keys() - pages.keys():
        skills.check_inside(root, folder / name)
        have[name].unlink()
        changed = True
    return changed


def render_installed(root: Path, addon: str, source: Path) -> bool:
    """Render one turned-on add-on's skill, its pages and its block into .orch/harness. True if it changed."""
    skill = f"orch-{addon}"
    files = [source / "SKILL.md", *(source / skills.TOPICS).glob("*.md")]
    if not any("{{" in f.read_text(encoding="utf-8") for f in files):
        return False  # a plain skill: install_skill already copied it
    folder = skills.harness_skill(root, skill)
    dest = folder / "SKILL.md"
    spec = description_spec(source)
    facts = facts_for(root, skill, spec or {})
    body, block = render_skill(source, facts, spec)
    body = skillstatus.mark_deprecated(body)
    changed = False
    if not dest.is_file() or dest.read_text(encoding="utf-8") != body:
        _safe_write(root, dest, body)
        changed = True
    if _write_topics(root, folder / skills.TOPICS, render_topics(source, facts)):
        changed = True
    if block:
        if (harness.current_block(root, addon) or "").strip() != harness.strip_comments(block).strip():
            skills.set_block(root, addon, block, addon=True)
            changed = True
    return changed


def refresh_skills(root: Path, say: bool = True) -> list[str]:
    """Render the skills of every turned-on add-on that says what is on. Writes only on change."""
    from orch import addons

    changed = []
    found = addons.discover()
    for name in sorted(addons.active(root)):
        m = found.get(name)
        if not m or "skill" not in m:
            continue
        source = m["dir"] / m["skill"]
        if not (source / "SKILL.md").is_file():
            continue
        if render_installed(root, name, source):
            changed.append(name)
    if sync_github(root):
        changed.append(GITHUB_SKILL)
    if changed:  # where links are not allowed (Windows) agents read copies: they get the new text too
        harness.sync_copies(root, skills._skill_places(root), skip=skills.off_names(root))
    if changed and say:
        print(MESSAGE, file=sys.stderr)
    return changed
