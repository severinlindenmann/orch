"""`orch start --install-service` (Linux): this workspace's background add-ons come back after a restart.

One systemd user unit per workspace in ~/.config/systemd/user, under the person's own account (no admin
rights). It runs the same `orch start --no-open` a person types, with the PATH of the terminal that installed
it plus the folders the agent tools were found in: the service manager's own PATH has no ~/.local/bin and no
npm folder (ORCH-4460). `orch stop --remove-service` and `orch uninstall` take it out again."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from orch import adapters, addons, launchenv
from orch.errors import Refused

PREFIX = "orch-workspace-"
LINUX_ONLY = (
    "orch can install itself as a service on Linux only. Here, run orch start after you sign in. "
    "Nothing was changed."
)
NO_MANAGER = (
    "The service manager of your account (systemd) does not answer here, so orch cannot install a service. "
    "Sign in to this computer directly as this user (not through su or sudo) and try again. "
    "Nothing was changed."
)
HOME_ELSEWHERE = (
    "This terminal uses another home folder than your account's service manager, so a service installed here "
    "would never start. Open a normal terminal and try again. Nothing was changed."
)


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def _folder() -> Path:
    return Path.home() / ".config" / "systemd" / "user"


def unit_path(root: Path) -> Path | None:
    """This workspace's unit file (there or not); None while the workspace has no id of its own yet."""
    wid = addons.workspace_id(root)
    return _folder() / f"{PREFIX}{wid}.service" if wid else None


def _plain(value: str) -> str:
    """systemd expands %x in every setting: a literal % is %%. A line break would start a new setting."""
    if any(ord(c) < 32 for c in value):
        raise Refused("A folder name here has a line break in it, so orch cannot write a service for it.")
    return value.replace("%", "%%")


def _quoted(value: str) -> str:
    return '"' + _plain(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _program() -> str:
    """The orch command as an absolute path: the link on PATH (it survives an update) when it is this orch."""
    mine = addons.orch_bin()
    link = shutil.which("orch")
    if link and os.path.isabs(link) and os.path.realpath(link) == os.path.realpath(mine):
        return link
    if not os.path.isabs(mine):
        raise Refused("orch cannot tell where its own program is. Run orch doctor. Nothing was changed.")
    return mine


def service_path(program: str) -> str:
    """The PATH of the service: this terminal's without the terminal's own folders, orch's own folders, and
    the folder of every agent tool found on this computer."""
    names = [(adapters.load(n).get("detect") or {}).get("binary") for n in adapters.builtin_names()]
    found = [adapters.find_binary(n) for n in names]
    tools = tuple(dict.fromkeys(os.path.dirname(f) for f in found if f and os.path.isabs(f)))
    return launchenv.clean_path(os.environ.get("PATH"), (*launchenv.own_dirs(program), *tools))


def render(root: Path, program: str, path: str, env: dict[str, str] | None = None) -> str:
    # WorkingDirectory= takes the rest of the line as it is (quotes would be part of the path). In a command
    # line $ is special too, in Environment= it is not.
    run = _quoted(program).replace("$", "$$")
    more = "".join(f"Environment={_quoted(f'{k}={v}')}\n" for k, v in (env or {}).items())
    return (
        "# Written by orch start --install-service. Take it out with: orch stop --remove-service\n"
        "[Unit]\n"
        f"Description=orch in {_plain(root.name)}\n"
        "Wants=network-online.target\n"
        "After=network-online.target\n"
        "\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        f"WorkingDirectory={_plain(str(root))}\n"
        f"Environment={_quoted(f'PATH={path}')}\n"
        f"{more}"
        f"ExecStart={run} start --no-open\n"
        f"ExecStop={run} stop\n"
        "\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def installed(root: Path) -> bool:
    """This workspace has its service, for the folder it is in now (a moved workspace needs a new one)."""
    p = unit_path(root)
    try:
        return p is not None and f"WorkingDirectory={_plain(str(root.resolve()))}\n" in p.read_text("utf-8")
    except (OSError, UnicodeDecodeError, Refused):
        return False


def _tool(*argv: str, timeout: float = 30) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return subprocess.CompletedProcess(argv, 1, "", str(e))


def _systemctl(*args: str, timeout: float = 30) -> subprocess.CompletedProcess:
    return _tool("systemctl", "--user", *args, timeout=timeout)


def _check_manager() -> None:
    if not is_linux():
        raise Refused(LINUX_ONLY)
    cp = _systemctl("show-environment")
    if cp.returncode != 0:
        raise Refused(NO_MANAGER)
    home = next((x[5:] for x in cp.stdout.splitlines() if x.startswith("HOME=")), None)
    if home and os.path.realpath(home) != os.path.realpath(Path.home()):
        raise Refused(HOME_ELSEWHERE)


def _linger() -> str | None:
    """Turn on "start at boot, not at the first sign-in" for this account. None when it is on, else the one
    line an admin runs."""
    import pwd

    user = pwd.getpwuid(os.getuid()).pw_name

    def on() -> bool:
        cp = _tool("loginctl", "show-user", user, "--property=Linger")
        return cp.returncode == 0 and cp.stdout.strip() == "Linger=yes"

    if on():
        return None
    _tool("loginctl", "enable-linger")
    return None if on() else f"sudo loginctl enable-linger {user}"


def install(root: Path) -> dict:
    """Write, turn on and start this workspace's service. {"unit", "path", "admin_line"}; admin_line is what
    still has to be run by an admin for a start at boot, else None."""
    _check_manager()
    root = root.resolve()
    addons.workspace_id(root, create=True)
    program = _program()
    path = service_path(program)
    keep = {k: v for k in ("ORCH_HOME", "ORCH_HOME_STRICT") if (v := os.environ.get(k))}
    text = render(root, program, path, keep)
    p = unit_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    before = p.read_text(encoding="utf-8") if p.is_file() else None
    _write(p, text)
    # restart, not start: a service that is on already ("active" since its first start) takes the new PATH too
    for args in (("daemon-reload",), ("enable", p.name), ("restart", p.name)):
        cp = _systemctl(*args, timeout=300)
        if cp.returncode != 0:
            why = ((cp.stderr or "").strip().splitlines() or ["no reason given"])[0]
            if before is None:
                _drop(p)
                now = "it was taken out again"
            else:
                _write(p, before)
                _systemctl("daemon-reload")
                now = "the service you had before was put back"
            raise Refused(
                f"The service did not start, so {now}: {why} "
                "Run orch start to see what is wrong, then try again."
            )
    return {"unit": p.name, "path": path, "admin_line": _linger()}


def _write(p: Path, text: str) -> None:
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def _drop(p: Path) -> None:
    _systemctl("disable", p.name)
    p.unlink(missing_ok=True)
    _systemctl("daemon-reload")
    _systemctl("reset-failed", p.name)


def remove(root: Path) -> bool:
    """Take this workspace's service out; what it started is stopped by its own `orch stop`. False: none."""
    p = unit_path(root) if is_linux() else None
    if p is None or not p.is_file():
        return False
    _systemctl("stop", p.name, timeout=120)
    _drop(p)
    return True


def said(res: dict) -> list[str]:
    """What the person reads after the install."""
    if res["admin_line"]:
        return [
            "Installed as a service of your account. It starts again when you sign in.",
            f"To start it at boot, before anyone signs in, an admin runs once: {res['admin_line']}",
        ]
    return ["Installed as a service of your account. It starts again by itself after a restart."]
