"""Pairing with the relay: invites and connect codes, and the settings the admin shares (ORCH-4927, moved out
of relay.py).

Callers keep saying relay.<name>: relay.py imports every name of this module. What another file of the relay
client owns, and what tests replace on relay, is asked here as `relay.<name>`. `relay` is imported at the
bottom: relay.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import os
import re
import secrets
import shutil
import sys
import urllib.parse
from pathlib import Path

from orch import harness, keystore, net, people, skillrender, skills
from orch import home as orch_home
from orch.errors import Refused
from orch.text import clean_untrusted


def invite(root: Path, name: str, folder: str, group: str | None, admin_url: str, token: str) -> dict:
    """`orch relay invite`: add a workspace on the relay (admin API) and connect `folder` to it.
    `group`: a group id (grp_…) or name; without it the workspace is in no group."""
    body = _invite_body(name, group, admin_url, token)
    r = net.invite_service(root, "relay", folder, relay.connect, admin_url, token, body)
    return {**r, "group": body.get("group")}


def _invite_body(name: str, group: str | None, admin_url: str, token: str) -> dict:
    body: dict = {"name": name.strip(), "description": "", "tags": []}
    if not body["name"]:
        raise Refused("Give the new workspace a name.")
    if group:
        groups = net.items(net.admin_call(admin_url, token, "GET", "/admin/api/groups"))
        hit = [g for g in groups if group in (g.get("id"), g.get("name"))]
        if not hit:
            names = ", ".join(str(g.get("name")) for g in groups) or "none yet"
            raise Refused(f"There is no group {group} on the relay (groups: {names}). Pick one of them.")
        body["group"] = hit[0]["id"]
    return body


CODE_PREFIX = "orcc_"
CODE_FILE = "relay-code.json"  # in the private folder, only while a code is being used
_CODE_RE = re.compile(r"orcc_[A-Za-z0-9_-]{43}")


def invite_code(root: Path, name: str, group: str | None, admin_url: str, token: str, move: bool) -> dict:
    """`orch relay invite --code`: a one-time connect code for a workspace on another computer (ORCH-4461).
    `move`: `name` (or id) is a workspace the relay has already; using the code disconnects its old computer.
    Returns {id, name, group, url, code, expires, moved}; the code is shown once and saved nowhere."""
    name = name.strip()
    if not name:
        raise Refused("Give the new workspace a name.")
    if move:
        if group:
            raise Refused("A moved workspace keeps its group. Leave out --group.")
        all_ws = net.items(net.admin_call(admin_url, token, "GET", "/admin/api/workspaces"))
        hit = [w for w in all_ws if w.get("id") == name] or [w for w in all_ws if w.get("name") == name]
        if len(hit) != 1:
            why = f"more than one workspace is called {name}" if hit else f"there is no workspace {name}"
            raise Refused(f"On the relay {why}. Pass the workspace's id (ws_…) from the relay admin page.")
        ws, body = hit[0]["id"], {}
    else:
        body = _invite_body(name, group, admin_url, token)
        made = net.admin_call(admin_url, token, "POST", "/admin/api/workspaces", body)
        if not isinstance(made, dict) or not made.get("id"):
            raise Refused("The admin page answered without a new workspace; nothing was made.")
        ws = made["id"]
    path = f"/admin/api/workspaces/{urllib.parse.quote(ws)}"
    try:
        got = net.admin_call(admin_url, token, "POST", f"{path}/connect-code", {"move": move})
        if not isinstance(got, dict) or not _CODE_RE.fullmatch(str(got.get("code"))) or not got.get("url"):
            raise Refused("the admin page answered without a code")
    except Refused as e:
        why = str(e)
        if getattr(e, "status", None) == 404:
            why = "this relay is too old for connect codes; update it first"
        if move:
            raise Refused(f"No connect code was made: {why}") from None
        try:
            net.admin_call(admin_url, token, "DELETE", path)
        except Refused:
            raise Refused(
                f"No connect code was made: {why}. The new workspace {name} ({ws}) is still on the relay; "
                "delete it on the relay admin page."
            ) from None
        raise Refused(f"No connect code was made: {why}. The new workspace was taken back.") from None
    return {
        "id": ws,
        "name": got.get("name") or name,
        "group": body.get("group"),
        "url": got["url"],
        "code": got["code"],
        "expires": got.get("expires"),
        "moved": move,
    }


def connect_code(root: Path, url: str, code: str) -> tuple[dict, str]:
    """`orch relay connect <address> --code`: become the workspace of a one-time code. This computer makes the
    access key itself and keeps it privately until the connect is through, so the same line can simply be run
    again when the answer was lost; the signing key is this computer's own too. No key file is ever copied."""
    url = net.clean_url(url)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise Refused("A connect code is only sent to an https:// address. Check the relay's address.")
    if not _CODE_RE.fullmatch(code):
        raise Refused("That is not a whole connect code (orcc_ and 43 characters). Copy it again.")
    # everything that can fail here comes before the code is used
    net.ensure_init(root)
    skills.ensure_gitignore(root)
    orch_home.key_dir(root, create=True)
    f = net.secrets_dir(root) / CODE_FILE
    mark = hashlib.sha256(code.encode("ascii")).hexdigest()
    kept = net.read_json(f, None)
    if isinstance(kept, dict) and kept.get("code_sha256") == mark and kept.get("token"):
        token = kept["token"]
    else:
        token = "orn_" + secrets.token_urlsafe(32)
        net.write_json(f, {"code_sha256": mark, "token": token}, True)
    try:
        # never after a redirect: the code goes to the address the person typed and nowhere else
        body = {"code": code, "token": token}
        _, got = net.call_json("POST", url + "/v1/connect", {}, body, timeout=30, redirects=False)
    except Refused as e:
        st = getattr(e, "status", None)
        if st is None or st >= 500:
            raise Refused(f"{e} Nothing is lost: run the same line again with the same code.") from None
        f.unlink(missing_ok=True)
        if st == 404:
            raise Refused(
                f"{net.shown_host(url)} does not know connect codes. Check the address, or ask your relay "
                "admin to update the relay."
            ) from None
        raise
    if not isinstance(got, dict) or not got.get("workspace"):
        raise Refused("The relay answered without a workspace. Run the same line again with the same code.")
    done = relay.connect(root, url, got["workspace"], token)
    f.unlink(missing_ok=True)
    return done


# ---- refresh ------------------------------------------------------------------------------------


def _safe_rel(rel: str) -> Path:
    if (
        not isinstance(rel, str)
        or not rel
        or rel.startswith(("/", "\\"))
        or "\\" in rel
        or "\x00" in rel
        or re.match(r"^[A-Za-z]:", rel)
    ):
        raise Refused(f"unsafe path {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts) or any(":" in p for p in parts):
        raise Refused(f"unsafe path {rel!r}")
    return Path(*parts)


def _snapshot(root: Path) -> dict:
    _, snap = relay._api(root, "GET", "/v1/refresh")
    if not isinstance(snap, dict) or not isinstance(snap.get("version"), int):
        raise Refused("The relay sent an unreadable snapshot. Nothing changed.")
    return snap


def _applied_version(root: Path):
    """The version of the last refresh that went in whole (shared.json), else None."""
    d = net.read_json(net.secrets_dir(root) / "shared.json", None)
    return d.get("version") if isinstance(d, dict) else None


def _after_release(root: Path, notes: list[dict]) -> None:
    """What a refresh let in or refused of the messages that waited for the relay's list (ORCH-5606). They
    are acked already, so this is their only chance: a released one is journaled (`orch relay inbox --since`
    and every watcher hear of it), a late delegate or start is answered Not started. Never fails a refresh."""
    try:
        d = root / ".orch" / "inbox"
        let_in = []
        for n in notes:
            if n.get("result") == "released" or n.get("notice"):  # or our own note in a refused one's place
                m = net.read_json(d / f"{n['id']}.json", None)
                if isinstance(m, dict) and m.get("id") == n["id"]:
                    let_in.append(m)
            elif isinstance(n.get("message"), dict):
                relay._tell_expired(root, n["message"])
        if let_in:
            relay._journal(root, let_in)
    except (Refused, OSError, ValueError, KeyError, TypeError) as e:
        relay.log_send_failure(root, "the messages a refresh let in", e)


def refresh(root: Path) -> str:
    """Apply the full snapshot whole or not at all. Returns a plain-words line."""
    # a cut phone the relay still lists: try again (ORCH-1162), before the snapshot, so it shows the result
    people.drop_cut_phones(root)
    had = _applied_version(root)
    snap = _snapshot(root)
    stage = root / ".orch" / "tmp-refresh"
    skipped: list[str] = []
    # ORCH-4459: one refresh writes at a time. The background service refreshes too (right after the relay was
    # turned on), and the one that ended first deleted the files the other was about to move into place.
    with relay.locked(root, wait=relay.LOCK_STALE, name="refresh.lock"):
        if _applied_version(root) not in (had, snap["version"]):
            snap = _snapshot(root)  # another refresh ended meanwhile: ours may be older, never put it back
        if stage.exists():
            shutil.rmtree(stage)
        removed = skills.removed_shared(root)
        notes: list[dict] = []
        before = {
            p.get("id"): p.get("name")
            for p in relay._read_dir(root).get("phones") or []
            if isinstance(p, dict)
        }
        try:
            names = _stage(stage, snap, skipped, removed)
            relay._commit(root, stage, snap, names, skipped, notes)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
            _after_release(root, notes)  # also when a later step of the refresh failed: they are let in
    gone_line = _drop_for_gone_phones(root, snap, before)
    _keep_policy(root, snap.get("policy"))
    from orch import onesend

    onesend.note_serves(root, snap)
    skillrender.refresh_skills(root)
    relay.sync_phone_views(root)
    with relay.locked(root):  # the refresh-hints waiting in the inbox are handled now
        for f in (root / ".orch" / "inbox").glob("m_*.json"):
            m = net.read_json(f, None)
            if isinstance(m, dict) and m.get("id") == f.stem and m.get("type") == "refresh-hint":
                relay._mark_seen(root, f.stem)
    n = len(snap.get("workspaces", {}).get("workspaces", []))
    p = len(snap.get("workspaces", {}).get("phones", []))
    msg = (
        f"Updated workspaces.json ({n} workspace{'s' if n != 1 else ''}"
        f" and {p} phone{'s' if p != 1 else ''} you can reach)"
    )
    if names:
        msg += f", shared skills: {', '.join(names)}"
    if skipped:
        msg += "\nSkipped: " + "; ".join(skipped)
    if gone_line:
        msg += "\n" + gone_line
    keys_line = _keys_to_turn_on(root, snap, names)
    if keys_line:
        msg += "\n" + keys_line
    with contextlib.suppress(Exception):  # the refresh itself already worked
        from orch import mcplist

        waits = mcplist.admin_waits(root)
        msg += "\n" + waits if waits else ""
    return msg


def _keys_to_turn_on(root: Path, snap: dict, names: list[str]) -> str:
    """MGMT-137: a shared skill names the keys it needs (`requires-logins` in its header); a stored key no
    profile uses yet is turned on for helpers with one click on the Skills page, said here once per refresh.
    Never raises (the refresh itself already worked)."""
    try:
        stored = {k["name"] for k in keystore.list_keys(root) if k.get("state") != keystore.NEEDS_REENTRY}
        used = {
            v
            for p in keystore.read_profiles(root).values()
            for sect in ("env", "files")
            for v in p.get(sect, {}).values()
        }
        need: dict[str, list[str]] = {}
        for sk in snap.get("skills", []):
            if not isinstance(sk, dict) or sk.get("name") not in names:
                continue
            meta = (sk.get("header") or {}).get("metadata") if isinstance(sk.get("header"), dict) else None
            raw = meta.get("requires-logins") if isinstance(meta, dict) else None
            for key in [x.strip() for x in raw.split(",")] if isinstance(raw, str) else []:
                if key in stored and key not in used:
                    need.setdefault(key, []).append(sk["name"])
        return "\n".join(
            f"The shared skill {', '.join(sks)} needs the key {key}: turn {key} on for helpers "
            "on the Skills page (Logins), one click."
            for key, sks in sorted(need.items())
        )
    except Exception:  # noqa: BLE001
        return ""


def _drop_for_gone_phones(root: Path, snap: dict, before: dict) -> str:
    """ORCH-2797/2798: saved messages for a phone the relay no longer lists (removed after a silent week,
    removed by the admin, signed out, or unticked for this workspace) would only be refused one by one with
    a notice that named no phone. They are taken out now, once, with one line that names the phone. A phone
    still listed keeps its messages. Never raises (the refresh itself already worked)."""
    try:
        listed = (snap.get("workspaces") or {}).get("phones")
        if not isinstance(listed, list):  # an older relay sends no phone list: nothing is known to be gone
            return ""
        now_ids = {p.get("id") for p in listed if isinstance(p, dict)}

        def gone(m: dict) -> bool:
            to = str(m.get("to") or "")
            return bool(re.fullmatch(r"ph_[a-z0-9]{10}", to)) and to not in now_ids

        per: dict[str, list[str]] = {}
        for item in relay.outbox_list(root):
            if gone(item):
                per.setdefault(item["to"], []).append(item["id"])
        if not per:
            return ""
        ids = set(relay.drop_from_outbox(root, gone))
        lines = []
        for ph, mids in per.items():
            mids = [x for x in mids if x in ids]
            if not mids:
                continue
            name = before.get(ph)
            who = f'"{" ".join(clean_untrusted(str(name), 60).split())}" ({ph})' if name else ph
            why = f"The phone {who} is no longer paired with this workspace: its saved messages were removed."
            for mid in mids:
                relay._record_not_sent(root, mid, why)
            n = len(mids)
            lines.append(
                f"{n} saved message{'s' if n != 1 else ''} for the phone {who} removed: it is no longer "
                "paired with this workspace. To reach it, its person signs in on it again."
            )
        return "\n".join(lines)
    except Exception:  # noqa: BLE001 - a damaged outbox entry never breaks a refresh
        return ""


def _keep_policy(root: Path, policy) -> None:
    """The admin's policy from the snapshot (usage-counts.md): kept so the core knows `off_by_admin`
    (config.share_counts_state) while the relay cannot be reached. A snapshot without one keeps the last."""
    if isinstance(policy, dict) and policy.get("usage_counts") in ("on", "off"):
        net.write_json(net.secrets_dir(root) / "policy.json", {"usage_counts": policy["usage_counts"]}, True)


PLATFORM_WORDS = {"macos": "macOS", "windows": "Windows", "linux": "Linux"}


def _this_platform() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


def _platform_refusal(sk: dict) -> str | None:
    """Why a shared skill cannot run on this computer, from `metadata.platforms` in the header the relay sends
    (skill format, ORCH-531); None when it can, when no platform is named, or when no listed word is known."""
    header = sk.get("header")
    meta = header.get("metadata") if isinstance(header, dict) else None
    raw = meta.get("platforms") if isinstance(meta, dict) else None
    if not isinstance(raw, str):
        return None
    known = [w for w in (p.strip().lower() for p in raw.split(",")) if w in PLATFORM_WORDS]
    here = relay._this_platform()
    if not known or here in known:
        return None
    return (
        f"made for {', '.join(PLATFORM_WORDS[w] for w in dict.fromkeys(known))}, not {PLATFORM_WORDS[here]}"
    )


def _stage(stage: Path, snap: dict, skipped: list[str], removed: dict | None = None) -> list[str]:
    """Stage the shared skills; a name a person removed here (skills.removed_shared) is not taken. shared.json
    keeps the version the admin offers of every shared skill, taken or not (the Skills page compares them)."""
    names = []
    offered: dict[str, int] = {}
    versions: dict[str, str] = {}
    for sk in snap.get("skills", []):
        name = sk.get("name") if isinstance(sk, dict) else None
        v = sk.get("version") if isinstance(sk, dict) else None
        if (
            isinstance(name, str)
            and relay.SKILL_RE.match(name)
            and isinstance(v, int)
            and not isinstance(v, bool)
        ):
            offered[name] = v
        if isinstance(name, str) and name in (removed or {}):
            continue
        try:
            if (
                not isinstance(name, str)
                or not relay.SKILL_RE.match(name)
                or name in relay.RESERVED
                or name.startswith("orch-")
            ):
                raise Refused(f"bad skill name {name!r}")
            why = _platform_refusal(sk)
            if why:
                raise Refused(why)
            files = sk.get("files")
            if not isinstance(files, dict) or not files:
                raise Refused("no files")
            base = stage / "skills" / name
            for rel, b64 in files.items():
                rp = _safe_rel(rel)
                try:
                    data = base64.b64decode(b64, validate=True)
                except (binascii.Error, TypeError):
                    raise Refused(f"bad data for {rel}") from None
                net.write_atomic(base / rp, data)
            net.write_atomic(base / relay.SHARED_MARK, b"")
            names.append(name)
            shown = sk.get("shown_version")
            if isinstance(shown, str) and shown:
                versions[name] = shown[:64]
        except Refused as e:
            if isinstance(name, str):
                shutil.rmtree(stage / "skills" / name, ignore_errors=True)
            skipped.append(f"skill {name}: {e}")
    mcp, cred = snap.get("mcp", {}), snap.get("credentials", {})
    if not isinstance(mcp, dict) or not isinstance(cred, dict):
        raise Refused("The snapshot has bad MCP or credentials. Nothing changed.")
    net.write_json(stage / "mcp.json", {"mcpServers": mcp}, True)
    net.write_json(
        stage / "shared.json",
        {"version": snap["version"], "skills": names, "offered": offered, "skill_versions": versions},
    )
    ws = snap.get("workspaces")
    if not isinstance(ws, dict) or not isinstance(ws.get("workspaces"), list):
        raise Refused("The snapshot has no workspace directory. Nothing changed.")
    net.write_json(stage / "workspaces.json", ws)
    return names


def _admin_keys(root: Path, cred: dict, skipped: list[str]) -> None:
    """The admin's keys go into the guarded orch home (keystore.set_admin: one rename, an interrupted refresh
    keeps the old keys), never into the workspace. No keys and no usable guarded home (nothing could be stored
    there): nothing to store. Keys but no usable home: Refused (_commit checks this first, before anything
    changes). A leftover credentials.json of an older refresh is always deleted (removing a secret is
    safe)."""
    paired = False
    try:
        orch_home.guarded_home(root)
        paired = True
    except Refused:
        if cred:
            raise
    if paired:
        skipped.extend(keystore.set_admin(root, cred))
    legacy = net.secrets_dir(root) / "credentials.json"
    if legacy.exists() or legacy.is_symlink():
        harness.check_private_path(root, legacy)
        legacy.unlink(missing_ok=True)


_OLD_SKILL = ".orch-old"


def _commit(
    root: Path, stage: Path, snap: dict, names: list[str], skipped: list[str], notes: list[dict]
) -> None:
    """notes: gets msgtrust.keep_listed's notes, what became of the messages that waited for this list."""
    from orch import procs

    agents = root / ".agents" / "skills"
    for n in names:  # refuse before changing anything
        dest = agents / n
        skills.check_inside(root, dest)
        if dest.exists() and not (dest / relay.SHARED_MARK).exists():
            raise Refused(f"{dest} exists and is not a shared skill. Nothing changed.")
    skills.check_inside(root, agents / "orch-relay")
    sec = net.secrets_dir(root)
    sec.mkdir(parents=True, exist_ok=True)
    skills.ensure_gitignore(root)
    for fn in ("credentials.json", "mcp.json", "shared.json"):
        harness.check_private_path(root, sec / fn)  # refuse before changing anything
    try:
        orch_home.guarded_home(root)
        pairs = True
    except Refused:
        if snap["credentials"]:
            raise
        pairs = False
    if pairs:  # pairing, binding, rights and readable key files: refuse before any change, with keys or not
        keystore.preflight(root)
    (agents / "orch-relay").mkdir(parents=True, exist_ok=True)
    # every other command reads it without the lock: on Windows an open file is waited out
    procs.replace(stage / "workspaces.json", agents / "orch-relay" / "workspaces.json")
    if pairs:  # first contact pins only this copy, never the file in the workspace folder (ORCH-2349)
        from orch import msgtrust

        msgtrust.keep_listed(root, snap["workspaces"], notes)
    gone = skills.removed_shared(root)  # read again: a person may have removed one while this refresh ran
    names[:] = [n for n in names if n not in gone]
    for n in names:
        # ORCH-3981: the old copy is moved aside whole and put back when the new one can't go in (a Windows
        # lock); deleting it first left a skill missing or half there
        dest, old = agents / n, agents / f".{n}{_OLD_SKILL}"
        if old.exists() and not dest.exists():
            os.replace(old, dest)  # last time neither copy went back in: the old one is the only one
        elif old.exists():
            shutil.rmtree(old, ignore_errors=True)
        if dest.exists():
            os.replace(dest, old)
        try:
            os.replace(stage / "skills" / n, dest)
        except OSError:
            if old.exists() and not dest.exists():
                os.replace(old, dest)
            raise
        shutil.rmtree(old, ignore_errors=True)  # a lock here only leaves a hidden copy, removed next time
    if agents.is_dir():  # shared skills that are no longer assigned
        for d in sorted(agents.iterdir()):
            if d.name.startswith(".") and d.name.endswith(_OLD_SKILL):
                base = d.name[1 : -len(_OLD_SKILL)]
                if (agents / base).exists() or base not in names:  # else the only copy: the next refresh
                    shutil.rmtree(d, ignore_errors=True)  # an old copy a lock kept last time
                continue
            if (
                d.is_dir()
                and not skills._is_link(d)
                and (d / relay.SHARED_MARK).exists()
                and d.name not in names
            ):
                shutil.rmtree(d)
                skills.unlink_skill(root, d.name)
    net.replace_private(stage / "mcp.json", sec / "mcp.json")
    if pairs:  # ORCH-4405: only a file that matches this hash (kept outside the folder) counts as the admin's
        from orch import mcplist

        mcplist.record_admin(root, snap["mcp"], snap.get("mcp_shared"))
    # before shared.json: a failure here leaves the old version, so the next refresh retries
    _admin_keys(root, snap["credentials"], skipped)
    skills.apply_agent_files(root)
    net.replace_private(stage / "shared.json", sec / "shared.json")


# ---- cut phones (ORCH-1162) -------------------------------------------------------------------


def drop_phone(root: Path, phone: str) -> str:
    """Take this workspace off a cut phone's list on the relay (relay-api.md `DELETE /v1/phones/<ph_id>`):
    the phone then sees nothing of this workspace any more, also what goes to `phones`. "off" = the relay
    took it off (204); "absent" = the relay says the phone does not have this workspace on its list (its own
    404 "No such phone."). Raises Refused otherwise: not reached, or a relay without this call (any other
    404); people.drop_cut_phones tries again on the next refresh."""
    if not isinstance(phone, str) or not people.PHONE_RE.fullmatch(phone):
        raise Refused("That is not a phone id (ph_...).")
    try:
        relay._api(root, "DELETE", f"/v1/phones/{phone}")
    except Refused as e:
        if getattr(e, "status", None) == 404 and "No such phone" in str(e):
            return "absent"
        if getattr(e, "status", None) == 404:
            raise Refused("The relay can't cut off phones yet: it needs an update.") from None
        raise
    return "off"


from orch import relay  # noqa: E402  (see the module text above)
