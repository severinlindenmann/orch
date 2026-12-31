"""A ticket's copies of projects, for a helper in the sandbox (ORCH-4382, `orch copy make` and `copy update`):
git makes and changes them inside, with the helper's own limits; orch outside says where they go, keeps the
list and puts right what names the project (sandbox_door, sandboxrun). The rest about copies: worktrees.py."""

from __future__ import annotations

import contextlib
import os
import secrets
import stat
from pathlib import Path

from orch import config, runs, sharedfolder, tickets, worktrees
from orch.errors import Refused


def _note_name(top: Path, dest: Path) -> str | None:
    """The name of git's note of the copy `dest` in the project `top`; None when the two do not name each
    other."""
    note = worktrees._gitdir_of(dest)
    try:
        if note is None or worktrees._is_link(note) or not worktrees._safe_project(note.name):
            return None
        back = Path((note / "gitdir").read_text(encoding="utf-8").strip())
        good = note.parent.resolve() == (top / ".git" / "worktrees").resolve()
        return note.name if good and back == dest / ".git" and not back.is_symlink() else None
    except (OSError, UnicodeDecodeError, RuntimeError):
        return None


def _copy_due(
    root: Path, ticket: str, project: str, made: bool = False, spare: bool = False
) -> tuple[Path, Path | None, str]:
    """Lock held by the caller: (the copy that is there, None, ""), or where a new one goes with the project's
    git folder and HEAD. Refused with a plain reason when none is due. `made`: a helper in the sandbox just
    made it (keep_copy), so the folder may be there. `spare`: the helper works on a spare computer: it always
    needs a copy, and those are counted for themselves, because a ticket goes there just when the places here,
    and so the copies, are taken."""
    names = worktrees.several_projects(root)
    if not names:
        raise Refused(
            "This workspace is not a folder of several git projects: orch makes this ticket's copy when "
            "the helper starts."
        )
    if project not in names:
        raise Refused(f"'{project}' is not one of this workspace's git projects ({', '.join(names)}).")
    group = worktrees.group_for(root, ticket)
    if group is None and config.copies_mode(root) == "off":
        raise Refused("Separate copies are turned off here: change the project in its own folder.")
    reg = worktrees.registry(root)
    ent = (reg.get(ticket) or {}).get("paths") or []
    if ent and not worktrees._is_multi(ent):
        raise Refused(f"Ticket {ticket} already has a copy of the whole folder.")
    for e in ent:
        if e.get("project") == project:
            there = Path(e["path"])
            if worktrees._mine(root, ticket, e) and worktrees._git_has_worktree(
                root / project, there, e["branch"]
            ):
                if made and e.get("note") != _note_name(root / project, there):
                    break  # made again under another of git's names: record that one
                return there, None, ""
            if not os.path.lexists(there):
                break  # removed outside orch (ORCH-6825): make it again, on the same branch
            raise Refused(
                f"The copy of {project} for {ticket} is not usable any more. Look at it with orch copy "
                "clean, or close the ticket and make a new one."
            )
    if config.copies_mode(root) == "off":  # an existing copy (above) is still found
        raise Refused("Separate copies are turned off here: change the project in its own folder.")
    if (
        not ent
        and not spare
        and config.copies_mode(root) == "together"
        and not worktrees._had_project_copy(root, ticket)
        and not sharedfolder.alive_in(root, root, ticket)
    ):
        raise Refused(
            "No other helper works in this workspace, so no copy is made: change the project in its "
            "own folder."
        )
    holds = any(Path(e["path"]).is_dir() for e in ent)  # this ticket has its place already
    if not holds and worktrees.count(root, places=True, spare=spare) >= config.copies_max(root):
        raise Refused(
            f"{config.copies_max(root)} separate copies exist already (the most at once): change the "
            "project in its own folder, or close a ticket with a copy first."
        )
    if group is None:  # the helper kept running and the folder is gone: make it again
        _, why = worktrees._group(root, ticket)
        group = worktrees.group_for(root, ticket)
        if group is None:
            raise Refused(why or f"orch cannot use the copy folder of ticket {ticket}.")
    dest = group / project
    if os.path.lexists(dest) and not made:
        raise Refused(f"{dest} is already there and is not a copy orch made. Nothing was made.")
    top = (root / project).resolve()
    repo = worktrees._repo(root / project)
    if repo is None or repo[1] != "" or repo[0] != top:
        raise Refused(f"{project} is not a git project with a commit. Nothing was made.")
    return dest, repo[0], repo[2]


def _make_inside(root: Path, ticket: str, project: str) -> tuple[Path, bool, list[str]]:
    """make_project_copy by a helper in the sandbox (ORCH-4382): the orch outside says whether and where and
    keeps the list; git works here, with the helper's own limits."""
    from orch import copy_start, sandbox_door

    at = sandbox_door.ask("copy-place", project=project)
    if "there" in at:
        return Path(at["there"]), False, []
    dest, top = Path(at["dest"]), Path(at["top"])
    if not dest.parent.is_dir():
        raise Refused(
            "The folder for this ticket's copies was not there when this helper started, so its sandbox has "
            f"no way to it. Start the ticket again: orch run start {ticket}"
        )
    with worktrees._scoped(root):
        start, old = copy_start.newest(top, project)  # ORCH-6850
        said = [old] if old else []
        if start:
            said += copy_start.catch_up(top, project, ticket, dest, start)
        entry, why = worktrees._add_copy(
            root, ticket, top, "", at["head"], dest, bring_back=False, start=start
        )
        if entry is None:
            raise Refused(f"{project}: {why}")
        try:
            notes = sandbox_door.ask("copy-made", project=project)["notes"]
        except Refused:
            worktrees._drop_partial(top, dest, entry["branch"], entry["_made"], entry["base"])
            raise
    return dest, True, said + notes


def place_for_copy(root: Path, ticket: str, project: str) -> dict:
    """For a helper in the sandbox (sandbox_door): the copy that is there, or where it may make one."""
    with worktrees._scoped(root), worktrees.start_lock(root):
        dest, top, head = _copy_due(root, ticket, project)
    return {"there": str(dest)} if top is None else {"dest": str(dest), "top": str(top), "head": head}


def keep_copy(root: Path, ticket: str, project: str) -> list[str]:
    """The helper in the sandbox made its copy there: into orch's list, once git names it as this ticket's."""
    with worktrees._scoped(root), worktrees.start_lock(root):
        dest, top, head = _copy_due(root, ticket, project, made=True)
        if top is None:
            return []
        branch = f"orch/{ticket}"
        real = not worktrees._is_link(dest) and dest.is_dir() and worktrees._is_our_worktree(top, dest)
        if not real or not worktrees._git_has_worktree(top, dest, branch):
            raise Refused(f"{dest} is not this ticket's copy of {project}. Nothing was kept.")
        entry = {"path": str(dest), "branch": branch, "base": head, "sub": ""}
        if _note_name(top, dest) is None:  # it names another copy's note
            raise Refused(f"{dest} is not this ticket's copy of {project}. Nothing was kept.")
        try:
            worktrees._register_copy(root, ticket, project, entry)
        except OSError as e:
            raise Refused(f"orch cannot write its list of copies: {e}") from None
    with contextlib.suppress(Exception):
        worktrees._record_on_ticket(root, ticket, entry)
    with worktrees._scoped(root):
        return worktrees._setup(root, ticket, entry, boxed=True)


def mend_notes(root: Path) -> None:
    """When a helper in the sandbox has ended: a copy of a project and git's note of it name each other and
    the project again. A helper could write these small files until its end, and git takes the settings and
    hooks of whatever project they name. orch's own list says what belongs in them. What
    cannot be put right is no copy to git any more, and the ticket says so."""
    for tid, held in worktrees.registry(root).items():
        for e in held["paths"]:
            name, project = e.get("note"), e.get("project")
            if not (isinstance(name, str) and worktrees._safe_project(name) and project):
                continue
            dest, note = Path(e["path"]), root / project / ".git" / "worktrees" / name
            if not os.path.lexists(dest):
                continue  # removed
            try:
                _mend(note, {"commondir": "../..\n", "gitdir": f"{dest / '.git'}\n"})
                _mend(dest, {".git": f"gitdir: {note}\n"})
            except OSError:
                aside = dest.with_name(f"{dest.name}-not-a-copy-{secrets.token_hex(4)}")
                with contextlib.suppress(OSError):
                    if worktrees._is_link(dest):
                        dest.unlink()
                    else:
                        os.rename(dest, aside)
                with contextlib.suppress(Exception):
                    say = f"The copy of {project} no longer belonged to its project, so orch moved it aside: "
                    tickets.log(root, tid, f"{say}{aside}. Look at it before you use anything in it.", "orch")


def _mend(folder: Path, files: dict[str, str]) -> None:
    """These plain files of the folder hold exactly these texts; anything else at their names goes. The folder
    is opened once and never through a link: a program the helper left behind may still move things."""
    d = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name, text in files.items():
            with contextlib.suppress(OSError):
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
                try:
                    plain = stat.S_ISREG(os.fstat(fd).st_mode)
                    if plain and os.read(fd, 65536) == text.encode():
                        continue
                finally:
                    os.close(fd)
            os.fchmod(d, 0o755)
            with contextlib.suppress(FileNotFoundError):
                if stat.S_ISDIR(os.stat(name, dir_fd=d, follow_symlinks=False).st_mode):
                    os.rename(name, f"{name}-{secrets.token_hex(4)}", src_dir_fd=d, dst_dir_fd=d)
            tmp = f".{secrets.token_hex(8)}.orch"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=d)
            with os.fdopen(fd, "wb") as out:
                out.write(text.encode())
            os.replace(tmp, name, src_dir_fd=d, dst_dir_fd=d)
    finally:
        os.close(d)


def _update_from(root: Path, ticket: str) -> tuple[Path, str]:
    """(the ticket's copy, the commit it is brought up to). Only reads; lock held by the caller."""
    top = worktrees._top_of(root)
    want = worktrees._want(root, ticket)
    if not top or not want or not worktrees._owned(root, want) or not worktrees._is_our_worktree(top, want):
        raise Refused("This ticket has no usable copy.")
    # The branch the work goes back to (noted when the copy was made), never whatever the project folder
    # happens to have checked out (a private branch of the person would travel along).
    origin = worktrees._copy_authority(root, ticket).get("origin_branch")
    if not isinstance(origin, str) or not origin.startswith("refs/heads/"):
        raise Refused("The original project branch was not recorded. A person needs to check it.")
    return want, worktrees._bb_read(top, ["rev-parse", "--verify", origin + "^{commit}"])


def update_from(root: Path, ticket: str) -> dict:
    """For a helper in the sandbox (sandbox_door): what it brings its copy up to."""
    with worktrees._scoped(root), runs.locked(root, worktrees.LOCK_ID, wait=worktrees.LOCK_WAIT):
        want, head = _update_from(root, ticket)
    return {"copy": str(want), "head": head}
