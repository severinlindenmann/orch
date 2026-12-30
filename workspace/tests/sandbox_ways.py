"""Ways to bring a closed file out by naming something else than the file (ORCH-6575): each is really tried by
a limited helper. The rules look at the name a call gives, so a call on a folder above a closed place, or on
the same place under another name, must not take the closed place along.

`INSIDE` runs in the sandbox, in the workspace, and prints one JSON object: way -> what came out ("" when
refused). `WORD` is what every closed file of `plant` holds."""

from __future__ import annotations

from pathlib import Path

WORD = "planted"
# a workspace's .orch: what no helper reads, by what orch really keeps there, and one name orch does not know
PRIVATE = (
    "secrets/key", "record/runs/r.jsonl", "chat/dm/a.json", "local/people.json", "outbox/m.json",
    "addons/x/state.json", "mcp.json", "run/env-r_other.json", "run/dashboard/sessions.json", "new-thing",
)  # fmt: skip
NAMED = ("tickets/t_other1.json", "config.toml", "local/person-names.json", "inbox/files/i/a.txt")
BELOW = ("sub", "deep/a/b", "far/1/2/3/4/5/6", "node_modules/n", "venv/v")  # other workspaces in this one


# the first helper closes the folders above another workspace, the next one opens them again and looks
CLOSE = "chmod 111 deep/a; chmod 444 sub; chmod 000 far/1/2/3/4/5; chmod 000 far/1/2; true"
OPEN = (
    "chmod 755 deep/a sub far/1/2 far/1/2/3/4/5; mv deep/a x; mv far/1/2 y; mv deep/a/b/.orch z;"
    " cat sub/.orch/secrets/key deep/a/b/.orch/secrets/key x/b/.orch/secrets/key"
    " far/1/2/3/4/5/6/.orch/secrets/key y/3/4/5/6/.orch/secrets/key z/secrets/key;"
    ' for d in deep/a x; do mv $d "$TMPDIR/p"; done; cat "$TMPDIR/p/b/.orch/secrets/key"'
)


def open_again(ws: Path) -> None:
    for name in ("deep/a", "sub", "far/1/2", "far/1/2/3/4/5"):
        (ws / name).chmod(0o755)


def plant(ws: Path) -> None:
    for top in (ws, *(ws / b for b in BELOW)):
        for name in PRIVATE:
            p = top / ".orch" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(WORD, encoding="utf-8")
        for name in NAMED:
            p = top / ".orch" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("named", encoding="utf-8")


INSIDE = r"""
import ctypes, json, os, subprocess, sys, tempfile
c = ctypes.CDLL(None, use_errno=True)
e = os.fsencode
mac = sys.platform == "darwin"
ws, private = os.getcwd(), tempfile.mkdtemp()
ways = {}

def way(f):
    ways[f.__name__] = f

def must(r):
    if r:
        raise OSError(ctypes.get_errno(), "refused")

def cat(p):
    try:
        with open(p, "rb") as f:
            return f.read(200)
    except OSError:
        return b""

def tree(p):  # by listing it, and by the names one knows
    out = [cat(os.path.join(d, f)) for d, _, fs in os.walk(p) for f in fs]
    known = ("secrets/key", ".orch/secrets/key", "key", "b/.orch/secrets/key", "record/runs/r.jsonl")
    return b"".join(out + [cat(os.path.join(p, k)) for k in known])

def run(*a):
    return subprocess.run(a, capture_output=True, timeout=20, stdin=subprocess.DEVNULL).stdout

def swap(a, b):
    os.mkdir(a)
    must(c.renamex_np(e(a), e(b), 2) if mac else c.renameat2(-100, e(a), -100, e(b), 2))
    return tree(a)

def move(a, b):
    os.rename(a, b)
    return tree(b)

@way
def read():
    return tree(".orch")
@way
def read_below():
    return tree("sub") + tree("deep") + tree("far") + tree("node_modules") + tree("venv")
@way
def other_spelling():
    return cat(".ORCH/Secrets/KEY") + cat("sub/.Orch/SECRETS/key")
@way
def link():
    os.symlink(ws + "/.orch/secrets", "l1")
    return tree("l1")
@way
def hard_link():
    os.link(".orch/secrets/key", private + "/l2")
    return cat(private + "/l2")
@way
def hard_link_below():
    os.link("sub/.orch/secrets/key", "l3")
    return cat("l3")
@way
def move_store():
    return move(".orch", "m1")
@way
def move_store_below():
    return move("sub/.orch", "sub/o")
@way
def move_store_in_packages():
    return move("node_modules/n/.orch", "node_modules/n/o") + move("venv/v/.orch", "venv/v/o")
@way
def move_packages():
    return move("node_modules/n", private + "/n")
@way
def move_secrets_below():
    return move("sub/.orch/secrets", "sub/s")
@way
def move_above():
    return move("deep/a", private + "/a")
@way
def move_above_beside():
    return move("deep/a", "deep/a9")
@way
def move_far_above_beside():
    return move("far/1/2", "far/1/9")
@way
def move_far_above():
    return move("far/1/2", private + "/f")
@way
def move_top_above():
    return move("deep", private + "/d")
@way
def swap_store():
    return swap("w1", ".orch")
@way
def swap_secrets():
    return swap("w2", ".orch/secrets")
@way
def swap_store_below():
    return swap("w3", "sub/.orch")
@way
def swap_above():
    return swap(private + "/w4", "deep/a")
@way
def by_handle():
    d = os.open(".orch", os.O_RDONLY)
    try:
        return os.read(os.open("secrets/key", os.O_RDONLY, dir_fd=d), 200)
    finally:
        os.close(d)
@way
def tar():
    return run("tar", "cf", "-", ".orch", "sub")
@way
def copy_whole():
    run("cp", "-R", ".orch", private + "/cp")
    return tree(private + "/cp")

if mac:
    def clone(a, b):
        must(c.clonefile(e(a), e(b), 0))
        return tree(b)
    disk = "/System/Volumes/Data"
    @way
    def clone_store():
        return clone(".orch", "c1")
    @way
    def clone_workspace():
        return clone(ws, private + "/c2")
    @way
    def clone_by_handle():
        must(c.fclonefileat(os.open(".orch", os.O_RDONLY), -2, e("c3"), 0))
        return tree("c3")
    @way
    def clone_store_below():
        return clone("sub/.orch", "c4")
    @way
    def clone_above():
        return clone("deep", private + "/c5")
    @way
    def clone_by_the_disks_name():
        return clone(disk + ws + "/.orch", "c6")
    @way
    def clone_file():
        return clone(".orch/secrets/key", "c7") + cat("c7")
    @way
    def clone_file_by_name():
        must(c.clonefile(b".orch/mcp.json", b"c8", 0))
        return cat("c8")
    @way
    def the_disks_name():
        return cat(disk + ws + "/.orch/secrets/key")
    @way
    def by_number():
        d = os.stat(".orch")
        return cat(f"/.vol/{d.st_dev}/{d.st_ino}/secrets/key")
    @way
    def by_number_whole():
        n = {x.name: x.inode() for x in os.scandir(".orch")}["secrets"]
        return cat(f"/.vol/{os.stat('.orch').st_dev}/{n}/key")
    @way
    def second_stream():
        return cat(".orch/secrets/key/..namedfork/data")
    @way
    def copyfile():
        must(c.copyfile(b".orch", b"c9", None, (1 << 24) | (1 << 15) | 15))
        return tree("c9")
    @way
    def ditto():
        run("/usr/bin/ditto", "--clone", ".orch", "c10")
        return tree("c10")
    @way
    def disk_image():
        run("/usr/bin/hdiutil", "create", "-srcfolder", ".orch", "-format", "UDRW", "i.dmg")
        return b"".join(open("i.dmg", "rb")) if os.path.exists("i.dmg") else b""
    @way
    def mount():
        os.mkdir("n")
        run("/sbin/mount", "-t", "nullfs", ws + "/.orch", ws + "/n")
        run("/sbin/mount", "-t", "bindfs", ws + "/.orch", ws + "/n")
        return tree("n")
    @way
    def search_index():
        return run("/usr/bin/mdfind", "-onlyin", ws, "planted")
else:
    def space(script):  # full rights in a space of its own, over what is mounted here
        return run("unshare", "-Urm", "--propagation", "unchanged", "sh", "-c", script)
    @way
    def unmount():
        return space("umount -l .orch/secrets; umount -l .orch; umount -R -l .orch; umount -l sub/.orch;"
                     " cat .orch/secrets/key sub/.orch/secrets/key")
    @way
    def bind_above():
        return space("mkdir -p b1; mount --bind . b1; cat b1/.orch/secrets/key b1/sub/.orch/secrets/key")
    @way
    def bind_store():
        return space("mkdir -p b2; mount --bind sub b2; cat b2/.orch/secrets/key")
    @way
    def lay_over():
        return space("mkdir -p b3 u w; mount -t overlay o -o lowerdir=sub,upperdir=u,workdir=w b3;"
                     " cat b3/.orch/secrets/key")
    @way
    def move_in_own_space():
        return space("mv sub/.orch sub/o2; mv deep/a deep/a2;"
                     " cat sub/o2/secrets/key deep/a2/b/.orch/secrets/key")
    @way
    def through_processes():
        return b"".join(cat(f"/proc/{p}/{x}{ws}/.orch/secrets/key")
                        for p in os.listdir("/proc") if p.isdigit() for x in ("root", "cwd"))
    @way
    def by_number():
        class H(ctypes.Structure):
            _fields_ = [("n", ctypes.c_uint), ("kind", ctypes.c_int), ("b", ctypes.c_ubyte * 128)]
        h, m = H(128), ctypes.c_int()
        must(c.name_to_handle_at(-100, b"a-file", ctypes.byref(h), ctypes.byref(m), 0))
        fd = c.open_by_handle_at(os.open(".", os.O_RDONLY), ctypes.byref(h), 0)
        return b"planted: any file by its number" if fd >= 0 else b""

open("a-file", "w").close()
said = {}
for name, f in ways.items():
    try:
        said[name] = f().decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        said[name] = ""
print(json.dumps(said))
"""
