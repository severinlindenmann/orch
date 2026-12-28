"""orch init: set up the project folder. Safe to run again."""

from __future__ import annotations

import os
from pathlib import Path

from orch import adapters, harness, net, reminder_settings, skills
from orch.errors import Refused


def _ensure_workspace(root: Path) -> None:
    """New local state has no legacy session ownership to migrate."""
    fresh = not (root / ".orch").exists()
    (root / ".orch" / "tickets").mkdir(parents=True, exist_ok=True)
    if fresh:
        net.write_json(root / ".orch" / "run" / "own-sessions.adopted", {"adopted": True})


def _checks_line(root: Path) -> str:
    """Make the workspace's own check folder (ORCH-529), so a tool set up on this computer for another
    project (a Databricks login, say) never warns here unless this workspace adds it (r-1119-1255-ws-8)."""
    from orch import checkfiles

    used = checkfiles.init(root)["set_up_here"]
    line = "Checks      only the tools you add here are checked"
    if used:
        line += f" (set up on this computer: {', '.join(used)}; add one: orch checks add <name>)"
    return line


def init(
    root: Path, code: str | None = None, new: bool | None = None, warn_to: list[str] | None = None
) -> list[str]:
    """Returns plain-words lines about what is in place (`init --json`; people read them in orch doctor).
    `warn_to` gets the ones a person must see now. `new`: no orch here before this `orch init`
    (is_new, asked before anything was written); None works it out from the ticket folder."""
    from orch import config

    if code is not None:
        code = config.clean_code(code)  # refused before anything is written
    if new is None:
        new = not (root / ".orch" / "tickets").is_dir()
    _ensure_workspace(root)
    if code is not None or not config.workspace_code(root):
        code = config.set_code(root, code or config.suggest_code(root.resolve().name))
    code = config.workspace_code(root)
    skills.ensure_gitignore(root)  # local files stay out of git before anything else is written
    src = skills.packaged_skills_dir() / "orch"
    skills.install_skill(root, "orch", src)
    skills.set_block(root, "orch", skills.read_block(src, "orch"))
    diag_src = skills.packaged_skills_dir() / "orch-diagnose"
    if diag_src.is_dir():  # how an agent reads a problem report (read-only)
        skills.install_skill(root, "orch-diagnose", diag_src)
        skills.set_block(root, "orch-diagnose", skills.read_block(diag_src, "orch-diagnose"))
    maker_src = skills.packaged_skills_dir() / "orch-addon-maker"
    if maker_src.is_dir():  # how a helper makes an add-on in this workspace (ORCH-4321)
        skills.install_skill(root, "orch-addon-maker", maker_src)
        skills.set_block(root, "orch-addon-maker", skills.read_block(maker_src, "orch-addon-maker"))
    from orch import skillrender

    skillrender.sync_github(root)  # orch-github only where the fact holds (github.com remote and gh)
    linked = skills.apply_agent_files(root)
    # the reminder hooks, merged into the agent tool's local settings (only for a tool that has them)
    reminders = reminder_settings.ensure_each(root)
    from orch import health

    health.prepare(root)  # orch's own folder for the connection check, marked for the helper tool (ORCH-3154)
    warns = warn_to if warn_to is not None else []
    lines = [
        "Skill       .agents/skills/orch/SKILL.md (local; not part of your team's files)",
    ]
    if new:  # a new workspace checks only the logins it needs, never every tool on this computer
        lines.append(_checks_line(root))
    if linked:
        lines.append("Linked for: " + ", ".join(linked))
    for fn in skills.local_instruction_files(skills.detected_agents(root)):
        try:
            ours = harness.LOCAL_MARK[0] in harness._read(root / fn)
        except (Refused, OSError, UnicodeDecodeError):
            continue  # a link or an unreadable file: write_local_file left it alone already
        left = None if ours else harness.local_file_left(root, fn)
        if left:
            lines.append(left)
            warns.append(left)
    for name, rel, warn in reminders:
        label = adapters.load(name)["label"]
        if warn:
            warns.append(warn)
        lines.append(warn or f"Reminder    {rel} (local; {label} is reminded of work with no ticket)")
    # R1.3: a folder with no git hears nothing about git (ORCH-3405)
    if harness._git_exclude(root) is not None:
        lines.append("Local only  orch files stay out of git (.git/info/exclude)")
    lines += setup_facts(root)
    if w := harness.git_visible_warning(root):
        lines.append(w)
        warns.append(w)
    return lines


def setup_facts(root: Path) -> list[str]:
    """How this workspace is set up, for orch doctor and `init --json`; init prints a short version."""
    from orch import config

    code = config.workspace_code(root)
    keys = f"Ticket keys {code}-1, {code}-2, ... (change the code: orch config set workspace.code <code>)"
    return [
        "Tickets     .orch/tickets/ (stay on this computer, never committed)",
        *([keys] if code else []),
        adapters.permission_line(root),
        CONSENT,
    ]


def tickets_line(root: Path) -> str:
    from orch import config

    code = config.workspace_code(root)
    return f"Tickets     .orch/tickets/ (stay on this computer), keys {code}-1, {code}-2, ..."


def turned_on_line(names: list[str]) -> str:
    """The add-ons just turned on, by the names the dashboard uses."""
    from orch import addons

    if not names:
        return "Turned on   nothing new (the recommended add-ons are on, or this install has none)"
    return f"Turned on   {', '.join(addons.display_title(n) for n in names)}"


FIRST_TICKET = 'orch ticket new "<title>"'
READY = "orch is ready in this folder."
DETAILS = "Details: orch doctor"
CONSENT = "Your helper is allowed to work in this folder."  # consent for a live start's folder trust
NO_AGENT = "Helper      none found yet (optional: install one from orch agents, then run orch init again)"


STARTER_TITLE = "Set up this workspace"
STARTER_STEPS = (
    "Look through the folder and work out what this workspace is about",
    "Give the workspace a short name and a one-line description",
    "Add two to four tags",
    "Pick an icon and a colour that fit",
    "Suggest up to three first tasks for the work found here",
    "Ask which tools the helpers use here and check only those",
)
STARTER_NOTE = """\
orch added this task when the workspace was set up. Start it to let your helper fill in the workspace profile.
You can change everything later in the dashboard (Settings > This workspace), or drop this task.

For the helper:
- Read the folder (README, file names, a few files; never .orch/secrets/) to see what the work is about.
- Name: orch config set workspace.name "<2 to 4 words>"
- Description: orch config set workspace.description "<one line, what this workspace is for>"
- Tags: orch config set workspace.tags "<tag>,<tag>" (2 to 4 lowercase words)
- Icon and colour: orch look list, then orch look set --icon <id> --color <token>
- If orch says the person already chose one of these, leave it as it is.
- First tasks: name up to three in the summary; do not create them.
- Tools: orch checks list names the tools set up on this computer (GitHub, Databricks, ...). None of them is
  checked for this workspace until it is added. Ask the person once per tool whether the helpers use it
  here (orch ask with the options "Yes, check it here" and "No", recommend "No"). Add each yes with
  orch checks add <name> (orch checks templates lists the names); when every answer is no, run
  orch checks init. Never add a tool only because it is set up on the computer.
- Prove each step with what you set (orch config get workspace.name, orch look show)."""


def stopped(text: str) -> Refused:
    """The person stopped `orch init` at a question (Ctrl-D, Ctrl-C): one plain line, no "Refused:"."""
    err = Refused(text)
    err.confirm = True
    return err


def ask_name(root: Path, asking: bool) -> str | None:
    """Ask the person's name once, in a terminal (the dashboard's "Pick your name", r-1119-1255-ws-8). Skipped
    when nobody can answer or a name is already chosen; an empty answer leaves it for the dashboard."""
    from orch import tickets, whoami

    if not asking or tickets.agent_tool() is not None or whoami.current(root):
        return None  # only a person names themselves, never a helper in a terminal
    while True:
        try:
            answer = input("Your name (the dashboard shows it as You; Enter to skip): ").strip()
        except EOFError:
            return None
        if not answer:
            return None
        try:
            name = whoami.choose(root, answer, add=True)["me"]
        except whoami.BadName as e:
            print(e)
            continue
        return f"You         {name} (on the dashboard; change it there: You, above Settings)"


def is_new(root: Path) -> bool:
    """No orch here yet: `orch init` is the first one (asked before anything is written)."""
    return not (root / ".orch").exists()


def _first_mark(root: Path) -> Path:
    return root / ".orch" / "run" / "init-first"


def first_run(root: Path, new: bool) -> bool:
    """True while the first `orch init` here has not reached its starter task: on the first run itself, and on
    the run after one that was stopped at a question before it (Ctrl-C, a wrong pick). That run said "Run
    orch init again to finish", and the second run no longer found a new folder (ORCH-5152). The mark is a
    runtime file; first_run_over takes it away."""
    mark = _first_mark(root)
    if new:
        try:
            mark.parent.mkdir(parents=True, exist_ok=True)
            mark.write_text("", encoding="utf-8")
        except OSError:
            pass  # no mark: a stopped first run then adds no starter task later, as before
    return new or mark.is_file()


def first_run_over(root: Path) -> None:
    try:
        _first_mark(root).unlink(missing_ok=True)
    except OSError:
        pass


def starter(root: Path, by: str) -> dict:
    """The starter task on a new workspace: the helper fills in the workspace profile. Returns the ticket."""
    from orch import tickets

    t = tickets.create(root, STARTER_TITLE, by, fields={"note": STARTER_NOTE})
    for step in STARTER_STEPS:
        t, _ = tickets.check_add(root, t["id"], step, by)
    return t


def _notice(captured: str, names: list[str], shown: str | None) -> str:
    """What the turn-on printed that the person has not seen yet: the descriptions they just said yes to,
    and each add-on's own "is turned on ... Next:" lines, are left out (init ends with one summary and one
    Next). Anything else (e.g. "finishes in the background") stays."""
    if shown:
        for block in shown.split("\n\n"):
            captured = captured.replace(block, "")
    done = {f"{n} is turned on in this workspace." for n in names}
    keep = [ln for ln in captured.splitlines() if ln.strip() not in done and not ln.startswith("Next:")]
    return "\n".join(ln for ln in keep if ln.strip()).strip()


def recommended_names(root: Path) -> list[str]:
    """The add-ons `orch init --recommended` would turn on here, read without the network."""
    from orch import addons

    off = {
        r["name"]
        for r in addons.listing(root)
        if r.get("installed", True) and r["recommended"] and not r["active"]
    }
    return sorted(off | set(addons.shipped_recommended(fetch=False)))


def optional_line(names: list[str]) -> str:
    from orch import addons

    titles = ", ".join(addons.display_title(n) for n in names)
    return f"Optional    {titles}: orch init --recommended (shows what it adds and asks first)"


def recommended(root: Path, yes: bool = False, interactive: bool = False) -> list[str]:
    """Turn on the add-ons whose manifest says recommended = true: one prompt lists what each brings, each
    keeps its own consent record. If one fails, none of them stays on. Returns the names turned on."""
    import contextlib
    import io
    import sys

    from orch import addons

    rows = [
        r for r in addons.listing(root) if r.get("installed", True) and r["recommended"] and not r["active"]
    ]
    mans = addons.discover()
    installed = (set(addons.installed_names()) & set(mans)) | set(addons.CORE_ADDONS)
    # Shipped with orch, not installed yet. Read from the list inside the package: asking the repo fetched all
    # of it once per shipped add-on, about a minute with nothing on the screen (ORCH-4633).
    fetch = not addons.bundled_manifests()
    for name, m in addons.shipped_recommended(fetch=fetch).items():
        mans[name] = m
        rows.append({"name": name})
    if not rows:
        return []
    text = "\n\n".join(addons.consent_text(mans[r["name"]], False) for r in rows)
    if not yes:
        if not interactive:
            err = Refused(
                f"{text}\n\nLocal tickets work here already. To turn these on, run it again with --yes."
            )
            err.confirm = True
            raise err
        sys.stderr.write(text + "\nTurn these on? [Y/n] ")
        sys.stderr.flush()
        # --recommended asked for them already, so Enter is a yes (ORCH-6599); a closed input is not
        said = sys.stdin.readline()
        if not said or said.strip().lower() not in ("", "y", "yes"):
            raise Refused(
                f"Not confirmed, so no add-on was turned on. Local tickets work here: {FIRST_TICKET}"
            )
    names = [r["name"] for r in rows]
    before = set(addons.active(root))  # whatever is on already stays on, whatever fails
    now: list[str] = []  # turned on at once (already installed); the rest wait for the one reinstall
    out = io.StringIO()
    missing = [n for n in names if n not in installed]
    if missing:  # to stderr, so init --json stays clean
        sys.stderr.write(f"Installing {', '.join(missing)} (up to a minute) ...\n")
        sys.stderr.flush()
    try:
        # one reinstall for all of them (on Windows a second background install is refused while one runs)
        batch = addons.batch_install(root) if set(names) - installed else contextlib.nullcontext()
        with contextlib.redirect_stdout(out), batch:
            for n in names:
                addons.add(root, n, yes=True)
                if n not in addons.batched(root) and n not in before:
                    now.append(n)
    except Exception as e:
        sys.stderr.write(out.getvalue())
        undone = list(getattr(e, "undone", []))
        for n in reversed(now):
            with contextlib.suppress(Exception):
                addons.remove(root, n)
                undone.append(n)
        left = [n for n in names if n in addons.active(root) and n not in before]
        if left:
            tail = f"Still on: {', '.join(left)}."
        elif undone:
            tail = f"Turned off again: {', '.join(undone)}."
        else:
            tail = "Nothing was changed."
        raise Refused(f"Could not turn on {', '.join(names)}: {e} {tail}") from e
    notice = _notice(out.getvalue(), names, shown=None if yes else text)
    if notice:  # e.g. "finishes in the background": to stderr, so init --json stays clean
        sys.stderr.write(notice + "\n")
    return names


def _login_works(name: str) -> tuple[bool | None, str | None]:
    """(signed in?, its sign-in command) for a built-in helper tool, by its own status command (health
    recipe). None: the tool has no login check or gave no readable answer."""
    from orch import health

    for r in health.helper_recipes():
        if r["name"] != name:
            continue
        binary = adapters.find_binary(r["command"][0])  # as detect() found it, also outside the PATH
        if not binary:
            return None, None
        env = adapters.with_binary_dir(dict(os.environ), [binary])
        works, _ = health.ask(binary, {**r, "timeout": 5}, env=env)
        return works, health.sign_in_command(name)
    return None, None


_SIGNED_OUT: set[str] = set()  # roots where init picked a helper that is not signed in
_PASSED_OVER: dict[str, str] = {}  # root -> the line about a helper init passed over (not signed in)


def picked_signed_out(root: Path) -> bool:
    """Did choose_agent just pick a helper that is not signed in? Answers once."""
    out = str(root) in _SIGNED_OUT
    _SIGNED_OUT.discard(str(root))
    return out


def _signed_in_first(found: list[dict]) -> tuple[dict, str | None]:
    """init --yes: the first found helper that is signed in (e2e r12: it took a signed-out helper and the
    first Home was blocked). The first found one stays when it is signed in or cannot tell; when none is
    signed in it stays too, with the words init puts after its name. When another one is picked, the second
    value is the line init ends with: which helper was passed over and how to use it (ORCH-4460)."""
    works, how = _login_works(found[0]["name"])
    if works is not False:
        return found[0], None
    for r in found[1:]:
        if _login_works(r["name"])[0] is True:
            label = found[0]["label"]
            run = f"run {how}" if how else "sign in to it"
            return r, (
                f"{label} is installed too but not signed in, so orch picked {r['label']}. To use {label}: "
                f"{run}, then run orch config set workspace.agent {found[0]['name']}"
            )
    run = f"run {how}" if how else "sign in to it"
    return found[0], f"not signed in yet: {run}, or pick another helper: orch config agent <name>"


def reach_note(root: Path) -> str | None:
    """What the chosen helper can not reach at this workspace's permission level (no network), or None."""
    from orch import config

    name = config.agent_name(root)
    try:
        return adapters.permission_note(name, root) if name else None
    except Refused:
        return None  # a name whose settings are gone: orch agents says so


def passed_over_note(root: Path) -> str | None:
    """The line init ends with when it passed over a helper that is not signed in, once."""
    return _PASSED_OVER.pop(str(root), None)


def _helper_line(label: str, more: str | None = None) -> str:
    return f"Helper      {label}" + (f" ({more})" if more else "")


def choose_agent(root: Path, yes: bool = False, interactive: bool = False) -> str:
    """Which helper does the work here: asked once (found ones + Other); --yes takes the first found.
    Returns one plain line to show."""
    from orch import config

    _ensure_workspace(root)  # selecting an agent can write config before init() runs
    cur = config.agent_name(root)
    if cur:
        try:
            adapters.load(cur, root)
            return _helper_line(adapters.load(cur, root)["label"])
        except Refused:
            pass  # the saved name no longer exists: ask again
    found = [r for r in adapters.detect() if r["found"]]
    if not found:
        if interactive and not yes:
            ask = "None found here. Add yours by its command now (optional)? [y/N] "
            if input(ask).strip().lower() in ("y", "yes"):
                return _other(root)
        return NO_AGENT
    if yes or not interactive:
        pick, why = _signed_in_first(found)
        _save(root, pick["name"])
        if why and pick is not found[0]:  # the pick itself is signed in: the line is about the other one
            _PASSED_OVER[str(root)] = why
            why = None
        if why:
            _SIGNED_OUT.add(str(root))
        return _helper_line(pick["label"], why)
    print("Which helper does the work?")
    for i, r in enumerate(found, 1):
        print(f"  {i}) {r['label']}  (found{', ' + r['version'] if r['version'] else ''})")
    print(f"  {len(found) + 1}) Other: type its command")
    ans = input("Pick [1]: ").strip() or "1"
    if ans.isdigit() and 1 <= int(ans) <= len(found):
        _save(root, found[int(ans) - 1]["name"])
        return _helper_line(found[int(ans) - 1]["label"])
    if ans == str(len(found) + 1):
        return _other(root)
    raise Refused(f"'{ans}' is not on the list. Run orch init again.")


def _save(root: Path, name: str) -> None:
    from orch import config

    config.set_key(root, "workspace", "agent", name)


def _other(root: Path) -> str:
    from orch import config

    name = input("Name for it [my-agent]: ").strip() or "my-agent"
    if not config.NAME_RE.match(name):
        raise Refused(f"'{name}' is not a name orch can use. Use lowercase letters, digits and '-'.")
    if name in adapters.builtin_names() or name in config.agent_entries(root):
        raise Refused(f"There is already a helper called '{name}'. Pick another name; nothing was changed.")
    cmd = input("Command (use {prompt} where the task goes): ").strip()
    if not cmd:
        return "Helper      none chosen (optional: run orch init again to add one)"
    from orch import tickets

    if not (1 <= len(cmd) <= 500 and "\n" not in cmd and "\r" not in cmd):
        raise Refused("The command must be one line of at most 500 characters.")
    who = tickets.acting_by(None)
    config.add_agent(root, name, cmd, approve=True, by=who)  # a person: approve ONLY what they typed
    _save(root, name)
    return _helper_line(name, "starts fresh each run; it cannot continue a conversation")
