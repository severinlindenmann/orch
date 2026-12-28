"""Pinned server parts: one root-owned orch from a checked git commit, relay/publish/Kiri downloads checked against
two checksum sources, Caddy from its own package source with a pinned key, a backup before an upgrade and the
update policy under fleet.

Every function is check, change, check again and returns "ok" (nothing to do) or "changed". Nothing here runs on
import; every command goes through a System, so tests run without a server.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import platform
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

from .aptline import CADDY_REPO_LINE
from .fleetfile import Refused

ORCH_REPO = "https://github.com/severinlindenmann/orch"
RELEASES = ORCH_REPO + "/releases/download"
KIRI_RELEASES = "https://github.com/libracoder/kiri/releases/download"
TOOL_BASE = Path("/opt/orch/fleet")
DOWNLOADS = Path("/var/lib/orch-fleet/downloads")
BACKUPS = Path("/var/backups/orch-fleet")
MAX_DOWNLOAD = 300 * 1024 * 1024

# Caddy's package key (dl.cloudsmith.io/public/caddy/stable/gpg.key), fingerprint read from that file over HTTPS
# on 18 Dec 2026. A different key is refused: nothing is added to apt then.
CADDY_KEY_URL = "https://dl.cloudsmith.io/public/caddy/stable/gpg.key"
CADDY_KEY_FINGERPRINT = "65760C51EDEA2017CEA2CA15155B6D79CA56EA34"
CADDY_KEYRING = Path("/usr/share/keyrings/caddy-stable-archive-keyring.gpg")
CADDY_SOURCES = Path("/etc/apt/sources.list.d/caddy-stable.list")

UPDATE_TIMERS = ("orch-relay-update-check.timer", "orch-publish-update-check.timer")
SERVICE_DATA = {  # what a backup before an upgrade keeps
    "relay": ("/etc/orch-relay", "/var/lib/orch-relay"),
    "publish": ("/etc/orch-publish", "/var/lib/orch-publish"),
}
DEB_ARCH = {"x86_64": "amd64", "aarch64": "arm64"}
# by its path: the commands that run as a workspace user get a bare PATH (/usr/bin:/bin) and runuser is in
# /usr/sbin on Debian 13 and Ubuntu 24.04 (harness VM, ORCH-4481)
RUNUSER = "/usr/sbin/runuser"
# Root never changes into a workspace user's folder itself. The folder is the user's: a link put in its place would
# take root, and with it the user's program, into another user's closed home (ORCH-5003). Root starts in "/" and the
# user's own side changes folder, after runuser has dropped root; a folder that user cannot enter ends with NO_FOLDER.
NO_FOLDER = 96
USER_CD = f'cd -- "$1" || exit {NO_FOLDER}; shift; exec "$@"'


def as_user(user: str, folder: str, argv: list[str]) -> list[str]:
    """The command line that runs argv as this user inside folder (run it with cwd="/")."""
    return [RUNUSER, "-u", user, "--", "/bin/sh", "-c", USER_CD, "sh", str(folder), *argv]


RUN_LIMIT = 1800  # seconds one command may take


def _run_apart(argv: list[str], env: dict | None, stdin: str) -> subprocess.CompletedProcess:
    """Runs a workspace user's program in a session of its own. It is done when the program itself ends: a child it
    leaves behind with its output open is not waited for (#5887), what came out until then counts."""
    p = subprocess.Popen(argv, cwd=Path("/"), env=env, text=True, start_new_session=True, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # fmt: skip
    end, ended, feed = time.monotonic() + RUN_LIMIT, False, stdin
    try:
        while True:
            try:
                out, err = p.communicate(feed, timeout=1)
                break
            except subprocess.TimeoutExpired as e:
                feed = None  # given once; communicate goes on where it stopped
                if ended:  # a second after the program ended its output is still open: a child holds it
                    out, err = ((b or b"").decode("utf-8", "replace") for b in (e.output, e.stderr))
                    break
                ended = p.poll() is not None
                if not ended and time.monotonic() > end:
                    p.kill()
                    p.wait()
                    raise subprocess.TimeoutExpired(argv, RUN_LIMIT) from None
    finally:
        for f in (p.stdin, p.stdout, p.stderr):
            with contextlib.suppress(OSError):
                f.close()
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


class System:
    """The real server. Tests give a fake with the same methods."""

    def run(self, argv: list[str], *, cwd: Path | None = None, env: dict | None = None, check: bool = True,
            stdin: str | None = None):  # fmt: skip
        # a workspace user's program gets a session of its own and an empty stdin, never root's terminal (it could
        # type into it on kernels that still allow that)
        apart = argv[0] == RUNUSER
        if apart:
            cwd = Path("/")  # never a folder a workspace user owns: see USER_CD
        try:
            if apart:
                r = _run_apart(argv, env, stdin or "")
            else:
                r = subprocess.run(argv, cwd=cwd, env=env, input=stdin, capture_output=True, text=True,
                                   timeout=RUN_LIMIT, check=False)  # fmt: skip
        except FileNotFoundError as e:
            if (
                cwd is not None and not Path(cwd).is_dir()
            ):  # a missing folder is its own fault, not a program's
                raise Refused(f"The folder {cwd} is missing, so {argv[0]} could not run there.") from e
            # the program is not installed: answer like a shell does (exit 127); callers that check say it plainly
            r = subprocess.CompletedProcess(argv, 127, "", f"{argv[0]}: not installed")
        except (
            subprocess.TimeoutExpired
        ) as e:  # a stuck package install (seen on a slow VM): a plain line, not a crash
            shown = " ".join(a for a in argv[:6] if not a.startswith("-"))[:120]
            raise Refused(f"{shown} did not finish within {int(e.timeout) // 60} minutes. Run again.") from e
        if check and r.returncode != 0:
            last = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [""]
            shown = " ".join(a for a in argv[:6] if not a.startswith("-"))[:120]
            raise Refused(f"{shown} failed (exit {r.returncode}): {last[0][:300]}")
        return r

    def fetch(self, url: str, dest: Path, max_bytes: int = MAX_DOWNLOAD) -> None:
        if not url.startswith("https://"):
            raise Refused(f"Only https downloads are used: {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "orch-fleet"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r, open(dest, "wb") as f:
                got = 0
                while chunk := r.read(1 << 20):
                    got += len(chunk)
                    if got > max_bytes:
                        raise Refused(f"{url} is larger than expected. Nothing was installed.")
                    f.write(chunk)
        except OSError as e:
            raise Refused(
                f"Could not download {url} ({e.__class__.__name__}). Check the network, then run again."
            ) from None

    def arch(self) -> str:
        m = platform.machine().lower()
        return {"amd64": "x86_64", "arm64": "aarch64"}.get(m, m)

    def read(self, path: Path) -> str | None:
        try:
            return Path(path).read_text(encoding="utf-8")
        except (FileNotFoundError, NotADirectoryError):
            return None


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- one root-owned orch from a commit ---------------------------------------------------------------------------


def tool_dir(commit: str, addons: list[str], base: Path = TOOL_BASE) -> Path:
    """One folder per commit and add-on set: a Python environment cannot move after it is built (its programs
    name their folder), so it is built where it stays and never changed afterwards."""
    tag = hashlib.sha256(",".join(sorted(addons)).encode()).hexdigest()[:8]
    return base / f"{commit[:12]}-{tag}"


def orch_tool(
    commit: str, addons: list[str], sysm: System, base: Path = TOOL_BASE, repo: str = ORCH_REPO
) -> str:
    """orch at exactly `commit` under base/<commit12>-<add-ons>/venv with the named add-ons; base/current points
    at it. Workspace users run base/current/venv/bin/orch with their own orch folder: they can read it, not change
    it. Python packages come from orch's own lock file (uv sync --frozen)."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise Refused("releases.orch.commit must be a full 40-character commit id.")
    dest = tool_dir(commit, addons, base)
    want = commit + "\n" + ",".join(sorted(addons)) + "\n"
    if sysm.read(dest / "installed") == want and (dest / "venv" / "bin" / "orch").exists():
        _point_current(dest, base)
        return "ok"
    _public_dirs(base)
    if dest.exists():  # a build that stopped halfway (no "installed" file): start it again
        shutil.rmtree(dest)
    dest.mkdir(mode=0o755)
    try:
        src = dest / "src"
        sysm.run(["git", "init", "-q", str(src)])
        got = sysm.run(["git", "-C", str(src), "fetch", "-q", "--depth", "1", repo, commit], check=False)
        if got.returncode != 0:
            raise Refused(f"The orch commit {commit[:12]} could not be fetched from {repo}. Check "
                          "releases.orch.commit and the network. Nothing was installed.")  # fmt: skip
        sysm.run(["git", "-C", str(src), "checkout", "-q", "--detach", "FETCH_HEAD"])
        head = sysm.run(["git", "-C", str(src), "rev-parse", "HEAD"]).stdout.strip()
        if head != commit:
            raise Refused(
                f"The orch source is at {head[:12] or 'nothing'}, not at {commit[:12]}. Nothing was installed."
            )
        venv = dest / "venv"
        # Python itself under the shared folder too: uv's default is the building user's (root's) home, which
        # workspace users cannot read
        env = {
            **os.environ,
            "UV_PROJECT_ENVIRONMENT": str(venv),
            "UV_PYTHON_INSTALL_DIR": str(base / "python"),
        }
        sysm.run(
            ["uv", "sync", "--frozen", "--no-dev", "--no-editable", "--project", str(src / "workspace")],
            env=env,
        )
        extra = [
            str(src / "workspace-addons" / a)
            for a in sorted(addons)
            if (src / "workspace-addons" / a).is_dir()
        ]
        py = str(venv / "bin" / "python")
        for a in extra:  # each add-on's packages from its own lock file, with their checksums
            reqs = dest / f"requirements-{Path(a).name}.txt"
            sysm.run(
                [
                    "uv",
                    "export",
                    "--frozen",
                    "--no-dev",
                    "--no-emit-project",
                    "--project",
                    a,
                    "-o",
                    str(reqs),
                ],
                env=env,
            )
            sysm.run(["uv", "pip", "install", "--python", py, "--require-hashes", "-r", str(reqs)], env=env)
            sysm.run(["uv", "pip", "install", "--python", py, "--no-deps", a], env=env)
        for p in (dest, *dest.rglob("*")):  # readable by every workspace user, writable by root only
            if not p.is_symlink():
                os.chmod(p, 0o755 if p.is_dir() or os.stat(p).st_mode & 0o100 else 0o644)
        marker = dest / "installed"
        marker.write_text(want, encoding="utf-8")  # last: only a whole build counts as installed
        os.chmod(marker, 0o644)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    _point_current(dest, base)
    return "changed"


def _public_dirs(d: Path) -> None:
    """d and the folders above it that are made here, each 0755: mkdir's parents follow the umask (077 on the
    first boot), and a 0700 /opt/orch kept the relay user from its own binary (found on a Debian 13 VM)."""
    missing = [p for p in (d, *d.parents) if not p.exists()]
    for p in reversed(missing):
        p.mkdir(mode=0o755)
        os.chmod(p, 0o755)


def _point_current(dest: Path, base: Path) -> None:
    cur = base / "current"
    if cur.is_symlink() and os.readlink(cur) == dest.name:
        return
    tmp = base / f".current.{os.getpid()}"
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()
    tmp.symlink_to(dest.name)
    os.replace(tmp, cur)


# --- downloads checked against two checksum sources ---------------------------------------------------------------


def _pin(name: str, sha256: dict, arch: str) -> str:
    pin = sha256.get(arch)
    if not pin:
        raise Refused(f"releases.{name}.sha256 has no checksum for this server's processor ({arch}). Add it.")
    return pin


def _checked(path: Path, pin: str) -> bool:
    return path.is_file() and not path.is_symlink() and sha256_file(path) == pin


def _sums_line(text: str, filename: str) -> str | None:
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == filename and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
            return parts[0]
    return None


def _download(sysm: System, url: str, sums_url: str, filename: str, pin: str, dest: Path, what: str) -> str:
    """dest holds the checked file: its checksum equals the pin (fleet file or shipped list) AND the release's own list."""
    if _checked(dest, pin):
        return "ok"
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        sums = Path(tmp) / "sums"
        sysm.fetch(sums_url, sums, 1024 * 1024)
        listed = _sums_line(sums.read_text(encoding="utf-8", errors="replace"), filename)
        if listed is None:
            raise Refused(f"The release of {what} lists no checksum for {filename}. Nothing was installed.")
        if listed != pin:
            raise Refused(f"The checksum pinned for {what} differs from the release's own list. "
                          "Nothing was installed: check which one is right.")  # fmt: skip
        got = Path(tmp) / filename
        sysm.fetch(url, got)
        if sha256_file(got) != pin:
            raise Refused(f"The downloaded {what} does not match its checksum: the file was changed. "
                          "Nothing was installed.")  # fmt: skip
        os.chmod(got, 0o600)
        os.replace(got, dest)
    return "changed"


def source(name: str, version: str, arch: str) -> tuple[str, str, str]:
    """(address, address of the release's own checksum list, file name) of relay, publish or Kiri."""
    if name == "kiri":  # one SHA256SUMS for all its files
        filename = f"kiri_{version}_{DEB_ARCH[arch]}.deb"
        base = f"{KIRI_RELEASES}/v{version}"
        return f"{base}/{filename}", f"{base}/SHA256SUMS", filename
    filename = f"orch-{name}-linux-{arch}"  # orch releases have one .sha256 per file ("<hex>  <name>")
    base = f"{RELEASES}/{name}-v{version}/{filename}"
    return base, base + ".sha256", filename


def server_binary(name: str, release: dict, sysm: System, cache: Path = DOWNLOADS) -> tuple[Path, str]:
    """orch-relay or orch-publish at the pinned version for this processor."""
    arch, version = sysm.arch(), release["version"]
    pin = _pin(name, release["sha256"], arch)
    url, sums_url, filename = source(name, version, arch)
    dest = cache / f"{name}-v{version}-{arch}"
    return dest, _download(sysm, url, sums_url, filename, pin, dest, f"{name} {version}")


def kiri_package(release: dict, sysm: System, cache: Path = DOWNLOADS) -> tuple[Path, str]:
    arch = sysm.arch()
    if arch not in DEB_ARCH:
        raise Refused(f"Kiri has no package for this server's processor ({arch}).")
    pin = _pin("kiri", release["sha256"], arch)
    version = release["version"]
    url, sums_url, filename = source("kiri", version, arch)
    dest = cache / filename
    return dest, _download(sysm, url, sums_url, filename, pin, dest, f"Kiri {version}")


# --- backup before an upgrade, and the update policy ------------------------------------------------------------


def installed_version(service: str, sysm: System) -> str | None:
    exe = Path(f"/opt/orch/bin/orch-{service}")
    if not exe.exists():
        return None
    out = sysm.run([str(exe), "--version"], check=False).stdout.split()
    return out[1] if len(out) >= 2 else None


def backup(
    service: str, version: str | None, dest_base: Path = BACKUPS, sources: tuple[str, ...] | None = None
) -> Path:
    """A root-only tar.gz of the service's keys and data, made before its binary changes."""
    paths = [Path(p) for p in (sources if sources is not None else SERVICE_DATA[service]) if Path(p).exists()]
    dest_base.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(dest_base, 0o700)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    out = dest_base / f"{service}-{version or 'unknown'}-{stamp}.tar.gz"
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f, tarfile.open(fileobj=f, mode="w:gz") as tar:
        for p in paths:
            tar.add(p, arcname=p.as_posix().lstrip("/"))
    return out


def upgrade_needs_backup(service: str, want_version: str, sysm: System) -> str | None:
    """The installed version when a different one is about to replace it (so a backup is due), else None."""
    have = installed_version(service, sysm)
    return have if have and have != want_version else None


def update_policy(sysm: System) -> str:
    """Under fleet the only upgrade is a new version in the fleet file: the daily self-update look is turned off."""
    changed = False
    for timer in UPDATE_TIMERS:
        state = sysm.run(["systemctl", "is-enabled", timer], check=False).stdout.strip()
        if state in ("enabled", "enabled-runtime", "static"):
            sysm.run(["systemctl", "disable", "--now", timer])
            changed = True
    return "changed" if changed else "ok"


# --- Caddy package source with a pinned key ---------------------------------------------------------------------


def _armor_to_binary(text: str) -> bytes:
    if "-----BEGIN PGP PUBLIC KEY BLOCK-----" not in text:
        raise Refused("Caddy's package key is not a public key file. Nothing was added.")
    body = text.split("-----BEGIN PGP PUBLIC KEY BLOCK-----", 1)[1].split("-----END", 1)[0]
    lines = [ln.strip() for ln in body.strip().splitlines()]
    if ln_blank := next((i for i, ln in enumerate(lines) if not ln), None):
        lines = lines[ln_blank + 1 :]
    data = "".join(ln for ln in lines if ln and not ln.startswith("="))
    return base64.b64decode(data)


# A transferable public key: the primary key (6) and its certification packets (2), user ids (13), user attributes (17),
# subkeys (14) and trust packets (12). Anything else in the key file is refused.
KEY_PACKETS = {2, 6, 12, 13, 14, 17}


def _packets(binary: bytes):
    """(tag, body) of every OpenPGP packet (RFC 4880 4.2); anything that does not parse is refused."""
    i = 0
    while i < len(binary):
        b = binary[i]
        if not b & 0x80:
            raise Refused("Caddy's package key file is not a key file. Nothing was added.")
        if b & 0x40:  # new packet format
            tag = b & 0x3F
            if i + 1 >= len(binary):
                raise Refused("Caddy's package key file is cut off. Nothing was added.")
            l1 = binary[i + 1]
            if l1 < 192:
                hl, ln = 2, l1
            elif l1 < 224:
                hl, ln = 3, ((l1 - 192) << 8) + binary[i + 2] + 192
            elif l1 == 255:
                hl, ln = 6, int.from_bytes(binary[i + 2 : i + 6], "big")
            else:  # partial lengths are for data, never in a key file
                raise Refused("Caddy's package key file is not a plain key file. Nothing was added.")
        else:
            tag, lt = (b >> 2) & 0x0F, b & 3
            if lt == 3:
                raise Refused("Caddy's package key file is not a plain key file. Nothing was added.")
            hl = 1 + (1, 2, 4)[lt]
            ln = int.from_bytes(binary[i + 1 : i + hl], "big")
        if i + hl + ln > len(binary):
            raise Refused("Caddy's package key file is cut off. Nothing was added.")
        yield tag, binary[i + hl : i + hl + ln]
        i += hl + ln


def key_fingerprint(binary: bytes) -> str:
    """The v4 fingerprint of the one primary key in the file (RFC 4880 12.2), no gpg needed. A file with more
    than one primary key is refused: apt would trust every key in the keyring."""
    packets = list(_packets(binary))
    if any(tag not in KEY_PACKETS for tag, _ in packets):
        raise Refused("Caddy's package key file holds something other than one key. Nothing was added.")
    primaries = [body for tag, body in packets if tag == 6]
    if len(primaries) != 1:
        raise Refused(f"Caddy's package key file holds {len(primaries)} keys, not 1. Nothing was added.")
    body = primaries[0]
    if not body or body[0] != 4:
        raise Refused("Caddy's package key is not a version 4 public key. Nothing was added.")
    return hashlib.sha1(b"\x99" + len(body).to_bytes(2, "big") + body).hexdigest().upper()


def caddy_source(sysm: System, keyring: Path = CADDY_KEYRING, sources: Path = CADDY_SOURCES) -> str:
    """Caddy's apt source with its key checked against the pinned fingerprint (the key file apt reads is binary)."""
    have = sysm.read(sources)
    if (
        have == CADDY_REPO_LINE
        and keyring.exists()
        and key_fingerprint(keyring.read_bytes()) == CADDY_KEY_FINGERPRINT
    ):
        return "ok"
    with tempfile.TemporaryDirectory() as tmp:
        k = Path(tmp) / "caddy.key"
        sysm.fetch(CADDY_KEY_URL, k, 256 * 1024)
        binary = _armor_to_binary(k.read_text(encoding="utf-8", errors="replace"))
        got = key_fingerprint(binary)
        if got != CADDY_KEY_FINGERPRINT:
            raise Refused(
                f"Caddy's package key has the fingerprint {got}, not the one orch knows. Nothing was added."
            )
        keyring.parent.mkdir(parents=True, exist_ok=True)
        keyring.write_bytes(binary)
        os.chmod(keyring, 0o644)
    sources.parent.mkdir(parents=True, exist_ok=True)
    sources.write_text(CADDY_REPO_LINE, encoding="utf-8")
    os.chmod(sources, 0o644)
    return "changed"


# --- user namespaces for rootless Kiri (Ubuntu 24.04) -----------------------------------------------------------

USERNS_SYSCTL = Path("/proc/sys/kernel/apparmor_restrict_unprivileged_userns")


def userns_restricted(sysm: System, path: Path = USERNS_SYSCTL) -> bool:
    """True when AppArmor restricts unprivileged user namespaces (Ubuntu 24.04 default); Kiri setup handles it."""
    return (sysm.read(path) or "0").strip() == "1"
