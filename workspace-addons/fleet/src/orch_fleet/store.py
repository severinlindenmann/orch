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

    def __init__(self, get: list[str], put: list[str]):
        self.get_cmd = list(get)
        self.put_cmd = list(put)

    def _argv(self, cmd: list[str], name: str) -> list[str]:
        _item(name)
        return [a.replace("{name}", name) for a in cmd]

    def _run(self, argv: list[str], value: str | None):
        try:
            return subprocess.run(
                argv, input=value, capture_output=True, text=True, timeout=TIMEOUT, check=False,
                env={k: v for k, v in os.environ.items() if not k.startswith("ORCH_FLEET_")},
            )  # fmt: skip
        except FileNotFoundError:
            raise StoreError(f"The store program {argv[0]} is not installed on this server.") from None
        except subprocess.TimeoutExpired:
            raise StoreError(f"The store program {argv[0]} did not answer within {TIMEOUT} s.") from None

    def get(self, name: str) -> str | None:
        r = self._run(self._argv(self.get_cmd, name), None)
        if r.returncode != 0:
            return None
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
        return CommandStore(spec["get"], spec["put"])
    return FileStore(spec.get("folder"))


def to_text(raw: bytes) -> str:
    """Binary secrets (the relay master key is 32 raw bytes) are kept as hex text."""
    return raw.hex()
