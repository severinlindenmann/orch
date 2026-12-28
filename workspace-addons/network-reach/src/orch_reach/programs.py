"""The file system of the reach sandbox: a small tree of its own, with copies of the programs the person names.

Nothing of the computer is opened inside it: no folder, no settings file. A program is copied with the libraries it
loads; a script is not, because it needs more than itself."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from orch.errors import Refused

BASIC = (
    "sh", "bash", "cat", "ls", "cp", "mv", "rm", "mkdir", "touch", "echo", "printf", "test", "true", "false", "sleep",
    "head", "tail", "sort", "uniq", "wc", "cut", "tr", "tee", "date", "env", "basename", "dirname", "seq", "base64",
    "sha256sum", "id", "ln", "stat", "od", "diff", "grep", "sed", "awk", "find", "xargs", "gzip", "tar", "timeout", "curl",
)  # fmt: skip
NEEDED = ("sh", "cat", "ls")  # without these no command runs
WHERE = "/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin"
# Name lookup from the sandbox's own list; older systems keep it in a library that no program names.
EXTRA = ("libnss_files.so.2", "libnss_dns.so.2", "libresolv.so.2")
CERTS = ("/etc/ssl/certs/ca-*.crt", "/etc/pki/tls/certs/ca-bundle.crt")  # whom web programs trust
TOP = ("bin", "sbin", "lib", "lib32", "lib64", "libx32")
FOLDERS = ("proc", "dev", "work", "tmp", "etc", "run/orch", "usr/bin", "usr/lib")
FILES = {
    "etc/passwd": "reach:x:1000:1000::/work:/bin/sh\n",
    "etc/group": "reach:x:1000:\n",
    "etc/nsswitch.conf": "passwd: files\ngroup: files\nhosts: files dns\n",
    "etc/hosts": "",
    "etc/resolv.conf": "",
    "run/orch/command": "",
}


def _find(name: str) -> Path:
    if "/" in name or not name.strip():
        raise Refused(f"'{name}' is not a program's name. Give just the name, like psql.")
    # Debian and Ubuntu put a script in front of the database's own programs
    extra = os.pathsep.join(str(p) for p in sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True))
    exe = shutil.which(name, path=f"{extra}{os.pathsep}{WHERE}" if extra else WHERE)
    if exe is None:
        raise Refused(f"This computer has no program {name}. Install it, then run this again.")
    return Path(exe)


def _libraries(real: Path, name: str) -> list[Path]:
    with open(real, "rb") as f:
        if f.read(4) != b"\x7fELF":
            raise Refused(
                f"{name} is a script here, and a script needs more than itself. Name the program it starts instead."
            )
    r = subprocess.run(
        ["ldd", str(real)],
        capture_output=True,
        text=True,
        timeout=20,
        env={"PATH": WHERE, "LC_ALL": "C"},
        check=False,
    )
    out = []
    for line in r.stdout.splitlines():
        words = line.replace("=>", " ").split()
        if "not found" in line:
            raise Refused(f"{name} does not start on this computer: {words[0]} is missing.")
        out += [Path(w) for w in words if w.startswith("/")][-1:]
    return out


class _Tree:
    def __init__(self, top: Path):
        self.top = top
        self.done: dict[tuple[int, int], Path] = {}
        for t in TOP:  # one folder for programs and libraries where the computer has it so
            if os.path.islink(f"/{t}"):
                os.symlink(os.readlink(f"/{t}"), top / t)
        for d in FOLDERS:
            (top / d).mkdir(parents=True, exist_ok=True)
        for name, text in FILES.items():
            (top / name).write_text(text, encoding="utf-8")

    def copy(self, p: Path) -> None:
        """The content of p under p's own name; the same file under a second name takes no room."""
        real = os.stat(p).st_ino, os.stat(p).st_dev
        to = self.top / os.path.realpath(p.parent).lstrip("/") / p.name
        if to.exists():
            return
        to.parent.mkdir(parents=True, exist_ok=True)
        if real in self.done:
            os.link(self.done[real], to)
            return
        shutil.copyfile(p, to)
        to.chmod(0o755)
        self.done[real] = to


def build(to: Path, names: list[str]) -> list[str]:
    """Make the tree new at `to`, with the basic programs and `names`. Returns every program in it."""
    tmp = Path(tempfile.mkdtemp(prefix=".system-", dir=to.parent))
    try:
        tree, have = _Tree(tmp), []
        for name in dict.fromkeys((*BASIC, *names)):
            try:
                exe = _find(name)
                libs = _libraries(exe.resolve(), name)
            except Refused:
                if name in names or name in NEEDED:
                    raise
                continue
            tree.copy(exe)
            if not (tmp / "usr/bin" / name).exists():  # one place for all of them
                os.link(tmp / os.path.realpath(exe.parent).lstrip("/") / exe.name, tmp / "usr/bin" / name)
            for lib in libs:
                tree.copy(lib)
            have.append(name)
        for d in {p.parent for p in list(tree.done.values()) if ".so" in p.name}:
            for n in EXTRA:
                there = Path("/", d.relative_to(tmp), n)
                if there.exists():
                    tree.copy(there)
        for c in (str(p) for pattern in CERTS for p in Path("/").glob(pattern[1:])):
            if os.path.isfile(c):
                (tmp / c.lstrip("/")).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(c, tmp / c.lstrip("/"))
        old = to.with_name(".system-old")
        shutil.rmtree(old, ignore_errors=True)
        if to.exists():
            to.rename(old)
        tmp.chmod(0o755)
        tmp.rename(to)
        shutil.rmtree(old, ignore_errors=True)
        return have
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
