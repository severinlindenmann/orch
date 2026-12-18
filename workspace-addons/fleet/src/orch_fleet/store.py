"""Where fleet secrets live: one small interface, two kinds.

- file: one 0600 file per item in a root-only folder (default /var/lib/orch-fleet/store). On the same server as the
  installation it is warned about on every run: a rebuilt server loses it.
- command: the operator's own store program (Proton Pass, OpenBao, Bitwarden, gopass, ...). The value goes on
  stdin, never on the command line or in the environment; the program's own output is never shown, only its exit
  code and one fixed line, because some programs repeat values in their errors.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .fleetfile import ITEM_RE, Refused
from .runstate import _check_private, _write_private, ensure_dir, state_dir

TIMEOUT = 60
MISSING = 3  # the store program's exit code for "no such item" (see the recipes)
CLOUD_INIT = "/var/lib/cloud/instances"
CLOUD_INIT_COPIES = ("user-data.txt", "user-data.txt.i", "cloud-config.txt", "obj.pkl")


def cloud_init_copies(base: str = CLOUD_INIT) -> list[Path]:
    """Every file where cloud-init keeps the user-data of this server's boots."""
    root = Path(base)
    if not root.is_dir():
        return []
    return [p for d in sorted(root.iterdir()) for p in (d / n for n in CLOUD_INIT_COPIES) if p.is_file()]


class Bootstrap:
    """The store program's sign-in for the first run: a root-only KEY=VALUE file Terraform wrote. Its values reach
    only the store program's environment; after the last run of the first boot, the file and every cloud-init
    copy of the user-data that wrote it are deleted (forget). The provider's metadata address still serves the
    user-data: the firewall keeps workspace users away from it (fleet refuses a first sign-in with the firewall
    off), root and the relay and publish service users can still read it. So use a short-lived, single-use
    sign-in (a wrapped token, a secret-id with few uses) or rotate it right after the first boot."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._vals: dict[str, str] | None = None

    def values(self) -> dict[str, str]:
        if self._vals is None:
            self._vals = {}
            if not os.path.lexists(self.path):
                return self._vals  # used and deleted by an earlier run: the program signs in by itself now
            st = os.lstat(self.path)
            if not os.path.isfile(self.path) or os.path.islink(self.path) or st.st_uid != os.geteuid() \
                    or st.st_mode & 0o077:  # fmt: skip
                raise StoreError(
                    f"{self.path} must be a plain file of root's that only root can read (0600)."
                )
            for line in self.path.read_text(encoding="utf-8").splitlines():
                k, sep, v = line.partition("=")
                if sep and k.strip() and not k.lstrip().startswith("#"):
                    self._vals[k.strip()] = v.strip()
        return self._vals

    def forget(self, copies: list[Path] | None = None) -> list[str]:
        """The copies are found by the file's path, which the user-data names in plain text (its values are
        base64 there), so a run after a crash that already deleted the file still finds them."""
        gone = []
        if os.path.lexists(self.path):
            self.path.unlink()
            gone.append(str(self.path))
        mark = str(self.path).encode()
        for p in cloud_init_copies() if copies is None else copies:
            try:
                if mark in Path(p).read_bytes():
                    Path(p).unlink()
                    gone.append(str(p))
            except OSError:
                continue
        return gone


class StoreError(Exception):
    """A store program failed; the text never holds a value or the program's own output."""


def _item(name: str) -> str:
    if not ITEM_RE.fullmatch(name) or ".." in name.split("/"):
        raise Refused(f"'{name}' is not a valid store item name (letters, digits, . _ / -).")
    return name


class FileStore:
    kind = "file"
    warn = (
        "The secrets are kept in a folder on this server: a rebuilt server loses them. Use a store program."
    )

    def __init__(self, folder: Path | str | None = None):
        self.folder = Path(folder) if folder else state_dir() / "store"

    def _path(self, name: str) -> Path:
        return self.folder / (_item(name).replace("/", "__"))

    def exists(self, name: str) -> bool:
        return self.get(name) is not None

    def get(self, name: str) -> str | None:
        p = self._path(name)
        if not os.path.lexists(self.folder) or not os.path.lexists(p):
            return None
        _check_private(self.folder, True)
        _check_private(p, False)  # a link or a file of another user is refused, never read or replaced
        return p.read_text(encoding="utf-8")

    def put(self, name: str, value: str, rotate: bool = False) -> str:
        """'ok' when the same value is there, 'changed' when written; a different value needs rotate."""
        ensure_dir(self.folder)
        old = self.get(name)
        if old == value:
            return "ok"
        if old is not None and not rotate:
            raise Refused(
                f"The store already has a different value for {name}. It is kept; nothing was written."
            )
        _write_private(self._path(name), value)
        return "changed"


class CommandStore:
    kind = "command"
    warn = ""

    def __init__(self, get: list[str], put: list[str], bootstrap: Path | None = None):
        self.get_cmd = list(get)
        self.put_cmd = list(put)
        self.bootstrap = Bootstrap(bootstrap) if bootstrap else None

    def _argv(self, cmd: list[str], name: str) -> list[str]:
        _item(name)
        return [a.replace("{name}", name) for a in cmd]

    def _run(self, argv: list[str], value: str | None):
        try:
            return subprocess.run(
                argv, input=value, capture_output=True, text=True, timeout=TIMEOUT, check=False,
                env={**{k: v for k, v in os.environ.items() if not k.startswith("ORCH_FLEET_")},
                     **(self.bootstrap.values() if self.bootstrap else {})},
            )  # fmt: skip
        except FileNotFoundError:
            raise StoreError(f"The store program {argv[0]} is not installed on this server.") from None
        except subprocess.TimeoutExpired:
            raise StoreError(f"The store program {argv[0]} did not answer within {TIMEOUT} s.") from None

    def get(self, name: str) -> str | None:
        """The value; None only when the program says the item is missing (exit 3). Any other failure stops the run:
        a store that cannot be read must never look empty (setup would then make new keys)."""
        r = self._run(self._argv(self.get_cmd, name), None)
        if r.returncode == MISSING:
            return None
        if r.returncode != 0:
            raise StoreError(f"The store program could not read {name} (exit {r.returncode}). Check its sign-in; "
                             "nothing was changed.")  # fmt: skip
        return r.stdout.removesuffix("\n")  # the line end a program prints after the value

    def exists(self, name: str) -> bool:
        return self.get(name) is not None

    def put(self, name: str, value: str, rotate: bool = False) -> str:
        old = self.get(name)
        if old == value:
            return "ok"
        if old is not None and not rotate:
            raise Refused(
                f"The store already has a different value for {name}. It is kept; nothing was written."
            )
        argv = self._argv(self.put_cmd, name)
        r = self._run(argv, value)
        if r.returncode != 0:
            raise StoreError(f"The store program {argv[0]} could not save {name} (exit {r.returncode}). "
                             "Check that it is signed in, then run again.")  # fmt: skip
        return "changed"


def open_store(spec: dict | None):
    spec = spec or {"kind": "file"}
    if spec["kind"] == "command":
        return CommandStore(
            spec["get"], spec["put"], Path(spec["bootstrap"]) if spec.get("bootstrap") else None
        )
    return FileStore(spec.get("folder"))


def to_text(raw: bytes) -> str:
    """Binary secrets (the relay master key is 32 raw bytes) are kept as hex text."""
    return raw.hex()
