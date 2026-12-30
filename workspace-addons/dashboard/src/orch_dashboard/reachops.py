"""Settings > Computers, "In a customer's network" (ORCH-5235): the page's reads and clicks on the network-reach add-on.

Every read and write is the add-on's own command (`orch network-reach …`), so its rules stay the only ones: a customer, an
ok, the two codes and the allow for a ticket (ORCH-6609) are a signed-in person's, whom the command knows by the page's one-time grant. The page asks only
while the add-on is on, and shows nothing before a customer was added."""

from __future__ import annotations

import base64
import contextlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

# these need the person's grant (actions.PERSON_GRANT_OPS); to end reach only takes something away
GRANT_OPS = frozenset({"reach.add", "reach.ok", "reach.code", "reach.check", "reach.remove", "reach.allow"})
OPS = GRANT_OPS | {"reach.end"}
FILE_OPS = ("reach.add", "reach.ok")  # these bring the customer's letter or mail (server.BIG_OPS)
JOIN = ("relay", "code")  # of the answer to reach.add and reach.code: what the customer's person types there
FILE_MOST = 25 * 1024 * 1024
TIMEOUT = 90  # the relay may be asked three times
FIELDS = {
    "reach.add": {"customer", "from", "date", "until", "addresses", "file"},
    "reach.code": {"customer"},
    "reach.check": {"code"},
    "reach.remove": {"customer"},
    "reach.allow": {"ticket", "customer"},
    "reach.end": {"ticket"},
}
FIELDS["reach.ok"] = FIELDS["reach.add"]


def read(orch_bin: str | None, root: Path, *words: str) -> dict | None:
    from .data import run_orch

    out = run_orch(orch_bin, ["network-reach", *words], root, timeout=TIMEOUT)
    return out if isinstance(out, dict) else None


def status(orch_bin: str | None, root: Path) -> dict | None:
    """What the page shows; None when it could not be read."""
    out = read(orch_bin, root, "status", "--json")
    return out if out and isinstance(out.get("customers"), list) else None


def ok_file(orch_bin: str | None, root: Path, customer: str) -> tuple[str, bytes] | None:
    """(name, bytes) of the customer's letter or mail."""
    if not 1 <= len(customer) <= 60 or not customer.isprintable():
        return None
    out = read(orch_bin, root, "ok-file", "--json", "--", customer)
    if not out or not isinstance(out.get("path"), str):
        return None
    p = Path(out["path"])
    try:
        # the add-on's own folder and nothing else, whatever the answer says
        if p.is_symlink() or not p.resolve().is_relative_to((root / ".orch" / "local").resolve()):
            return None
        if not p.is_file() or p.stat().st_size > FILE_MOST:
            return None
        return str(out.get("name") or p.name), p.read_bytes()
    except OSError:
        return None


def words(op: str, args: dict, bad: type[Exception]) -> tuple[list[str], tuple[str, bytes] | None]:
    """(the words after `orch network-reach`, the file). The shape only: the add-on judges the values. Every value is one
    word after `--` or `--x=`, so none can turn into an option."""
    if extra := sorted(set(args) - FIELDS[op]):
        raise bad(f"Not allowed here: {', '.join(extra)}.")

    def text(k: str, what: str, most: int = 120) -> str:
        v = args.get(k)
        v = v.strip() if isinstance(v, str) else ""
        if not v or len(v) > most or not v.isprintable():
            raise bad(what)
        return v

    if op == "reach.end":
        return ["end", "--", text("ticket", "Which ticket?", 40)], None
    if op == "reach.check":
        return ["check", "--", text("code", "Type the code of the customer's computer.", 20)], None
    name = text("customer", "Which customer?", 60)
    if op == "reach.code":
        return ["code", "--", name], None
    if op == "reach.remove":
        return ["remove", "--", name], None
    if op == "reach.allow":
        return ["allow", "--", text("ticket", "Which ticket?", 40), name], None
    who = text("from", "Who at the customer gave the ok?")
    date = text("date", "Which day was the ok given?", 10)
    until = text("until", "Which is its last day?", 10)
    addresses = args.get("addresses")
    if (
        not isinstance(addresses, list)
        or not 1 <= len(addresses) <= 50
        or not all(isinstance(a, str) and 0 < len(a) <= 300 and a.isprintable() for a in addresses)
    ):
        raise bad("Name 1 to 50 addresses, like db.intern:5432.")
    f = args.get("file")
    try:
        file_name, data = f["name"], base64.b64decode(f["data"], validate=True)
    except (TypeError, KeyError, ValueError):
        raise bad("Choose the customer's letter or mail.") from None
    if not isinstance(file_name, str) or not data or len(data) > FILE_MOST:
        raise bad("Choose the customer's letter or mail, up to 25 MB.")
    more = [f"--from={who}", f"--date={date}", f"--until={until}", *(f"--address={a}" for a in addresses)]
    return ["add" if op == "reach.add" else "ok", *more, "--", name], (file_name, data)


@contextlib.contextmanager
def kept(file: tuple[str, bytes] | None):
    """`--ok=<file>` for the command: the picked file in a private folder, gone right after."""
    if file is None:
        yield []
        return
    # the name goes on the record: its last part only, without what a file system does not take
    name = "".join(
        c for c in file[0].replace("\\", "/").rpartition("/")[2] if c.isprintable() and c not in ':*?"<>|'
    )
    d = Path(tempfile.mkdtemp(prefix="orch-reach-"))
    try:
        p = d / (name.strip(" .")[-100:] or "ok")
        p.touch(mode=0o600)
        p.write_bytes(file[1])
        yield [f"--ok={p}"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def refusal(r: subprocess.CompletedProcess) -> str:
    """The add-on's own sentence for why not."""
    for line in reversed((r.stderr or "").splitlines()):
        with contextlib.suppress(ValueError):
            d = json.loads(line)
            if isinstance(d, dict) and isinstance(d.get("error"), str):
                return d["error"][:300]
    return "That did not work."


def answer(op: str, r: subprocess.CompletedProcess) -> tuple[int, str, dict | None]:
    """The page's answer: only the two ops that make a code for the customer's computer hand anything on."""
    if r.returncode != 0:
        return 422, refusal(r), None
    out = None
    with contextlib.suppress(ValueError):
        out = json.loads(r.stdout)
    return 200, "", out if isinstance(out, dict) and op in ("reach.add", "reach.code") else None
