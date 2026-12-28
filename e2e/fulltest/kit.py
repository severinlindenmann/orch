"""The full test kit (e2e/fulltest/README.md): start and end test environments, walk pages, join results.

    kit.sh areas                                 the 20 areas, what each needs, how many parts
    kit.sh parts <area>                          the parts of one area and their addresses
    kit.sh start <area> [--hours 3]              an own environment for this area; prints its name and addresses
    kit.sh list                                  the environments that run, and until when
    kit.sh orch <env> <workspace> <words...>     one orch command there, as the person at a terminal (--by agent:claude: as a helper)
    kit.sh walk <env|design> [--area A11] --out <folder> [...]   the walk helper (walk.cjs --help)
    kit.sh draft <walk folder> --by <who>        a result file with one entry per part, from a walk
    kit.sh join <results folder> --out <folder>  checks and joins the result files, writes the overview and the proposals
    kit.sh stop <env> | --all                    ends an environment and removes it

Environments live under ~/.orch-test (FULLTEST_ROOT: another folder in there). Each ends by itself at its limit.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
import results  # noqa: E402

MAX_ENVS = 4  # environments at once on one computer; each holds a dashboard, its add-on pages and sometimes two servers
START_MINUTES = 12
PARTS = json.loads((HERE / "parts.json").read_text(encoding="utf-8"))


class Stop(Exception):
    """A refusal or failure, said in one sentence with what to do next."""


def root() -> Path:
    import pwd

    test = Path(pwd.getpwuid(os.getuid()).pw_dir).resolve() / ".orch-test"
    r = Path(os.environ.get("FULLTEST_ROOT") or test / "fulltest").expanduser().resolve()
    if test not in r.parents:
        raise Stop(f"FULLTEST_ROOT must be a folder inside {test}, not {r}.")
    r.mkdir(parents=True, exist_ok=True, mode=0o700)
    return r


def alive(folder: Path) -> bool:
    try:
        pid = int((folder / "keeper.pid").read_text())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False
    said = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
    return "keeper.sh" in said  # not another program that got the number later


def environments() -> list[Path]:
    return sorted(p for p in root().glob("A??-*") if (p / "keeper.pid").exists())


def env_of(name: str) -> dict:
    p = root() / Path(name).name / "env.json"
    if not p.exists():
        raise Stop(f"No environment {name} runs. See them: kit.sh list; start one: kit.sh start <area>.")
    return json.loads(p.read_text())


def commit() -> str:
    return subprocess.run(["git", "rev-parse", "--short=10", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()


def servers() -> dict:
    """The relay and publish programs of this checkout: from FULLTEST_SERVERS, or built once per state of their code."""
    given = os.environ.get("FULLTEST_SERVERS")
    if given:
        found = {n: str(Path(given).expanduser().resolve() / f"orch-{n}") for n in ("relay", "publish")}
        missing = [p for p in found.values() if not Path(p).is_file()]
        if missing:
            raise Stop(f"FULLTEST_SERVERS has no {missing[0]}.")
        return found
    state = hashlib.sha256()
    for d in ("relay", "publish", "contracts", "workspace/src/orch_ui/static"):  # the last two are built into them
        for f in sorted(p for p in (REPO / d).rglob("*") if p.is_file() and not {"target", "node_modules"} & set(p.parts)):
            state.update(str(f.relative_to(REPO)).encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    keep = root() / "servers" / state.hexdigest()[:16]
    found = {n: str(keep / f"orch-{n}") for n in ("relay", "publish")}
    if all(Path(p).is_file() for p in found.values()):
        return found
    path = "/opt/homebrew/opt/rustup/bin" + os.pathsep + os.environ.get("PATH", "")
    if sys.platform == "darwin" and os.environ.get("FULLTEST_BUILD") != "1":
        raise Stop("This area needs the test relay, and building it here takes the whole computer for minutes. Start the area on a "
                   "spare Mac, or set FULLTEST_SERVERS to a folder with orch-relay and orch-publish (FULLTEST_BUILD=1 builds here).")
    if not shutil.which("cargo", path=path):
        raise Stop("This area needs the test relay, and Rust is not here to build it. Set FULLTEST_SERVERS to a folder with "
                   "orch-relay and orch-publish, or start it on a spare Mac.")
    env = {**os.environ, "PATH": path, "CARGO_INCREMENTAL": "0", "CARGO_PROFILE_DEV_DEBUG": "0",
           "CARGO_BUILD_JOBS": os.environ.get("CARGO_BUILD_JOBS", "3")}
    env.pop("CARGO_TARGET_DIR", None)  # a shared one mixes the programs of several checkouts (ORCH-5095)
    keep.mkdir(parents=True, exist_ok=True)
    for n in found:
        print(f"building the test {n} server (once for this state of its code) ...", flush=True)
        r = subprocess.run(["cargo", "build", "-q"], cwd=REPO / n, env=env, capture_output=True, text=True)
        if r.returncode:
            raise Stop(f"The {n} server did not build: {r.stderr[-600:]}")
        shutil.copy2(REPO / n / "target" / "debug" / f"orch-{n}", keep / f"orch-{n}.new")
        os.replace(keep / f"orch-{n}.new", keep / f"orch-{n}")
    return found


def area_of(name: str) -> dict:
    if name not in PARTS["areas"]:
        raise Stop(f"There is no area {name}. See them: kit.sh areas.")
    return PARTS["areas"][name]


def start(a) -> int:
    area = area_of(a.area)
    if area["start"] == "design":
        print("A11 needs no environment: kit.sh walk design --area A11 --keys --out <folder>")
        return 0
    if area["start"] == "elsewhere":
        raise Stop(f"{a.area} cannot run here. {area['where']}")
    if not 0 < a.hours <= 12:
        raise Stop("--hours must be more than 0 and at most 12.")
    running = [p.name for p in environments() if alive(p)]
    if len(running) >= MAX_ENVS:
        raise Stop(f"{len(running)} environments run already ({', '.join(running)}). End one first: kit.sh stop <env>.")
    bins = servers() if area["start"] == "network" else {}
    folder = root() / f"{a.area}-{secrets.token_hex(2)}"
    folder.mkdir(mode=0o700)
    log = folder / "keeper.log"
    with open(log, "w") as out:
        p = subprocess.Popen(["/bin/sh", str(HERE / "keeper.sh"), str(folder), "--area", a.area, "--hours", str(a.hours), "--commit", commit(),
                              "--bins", json.dumps(bins)], stdout=out, stderr=out, stdin=subprocess.DEVNULL, start_new_session=True)
    (folder / "keeper.pid").write_text(str(p.pid))
    end = time.time() + START_MINUTES * 60
    while not (folder / "env.json").exists():
        if p.poll() is not None or time.time() > end:
            said = log.read_text()[-1500:]
            finish(folder)
            raise Stop(f"The environment did not start:\n{said}")
        time.sleep(0.5)
    show(folder)
    return 0


def show(folder: Path) -> None:
    e = env_of(folder.name)
    print(f"{e['name']}  {area_of(e['area'])['name']}  (ends by itself {e['ends']})")
    for n, w in e["workspaces"].items():
        print(f"  {n:<14} {w['url']}   {w['path']}")
    for n, s in e["servers"].items():
        print(f"  {n:<14} {s['url']}")
    print("  " + "  ".join(f"{k}={v}" for k, v in e["ids"].items()))
    print(f"  look: kit.sh walk {e['name']} --out <folder>    end: kit.sh stop {e['name']}")


def finish(folder: Path) -> None:
    """End one environment and remove its folder. Only a folder this kit made (its name and keeper.pid say so)."""
    (folder / "stop").touch()
    end = time.time() + 90
    while alive(folder) and time.time() < end:
        time.sleep(0.5)
    if alive(folder):  # its own session: the keeper and what it started
        os.killpg(int((folder / "keeper.pid").read_text()), signal.SIGTERM)
        end = time.time() + 30
        while alive(folder) and time.time() < end:
            time.sleep(0.5)
    if alive(folder):
        raise Stop(f"{folder.name} does not end; see {folder}/keeper.log.")
    shutil.rmtree(folder, ignore_errors=True)


def stop(a) -> int:
    if a.all == bool(a.env):
        raise Stop("Name one environment, or --all.")
    todo = environments() if a.all else [root() / Path(a.env).name]
    for p in todo:
        if not (p / "keeper.pid").exists():
            raise Stop(f"There is no environment {a.env}. See them: kit.sh list.")
        finish(p)
        print(f"{p.name} ended and removed")
    return 0


def listing(a) -> int:
    found = environments()
    for p in found:
        if alive(p) and (p / "env.json").exists():
            show(p)
        else:
            print(f"{p.name}  {'starting or ending' if alive(p) else 'ended; remove it: kit.sh stop ' + p.name}")
    if not found:
        print("No environment runs. Start one: kit.sh start <area>.")
    return 0


def orch(a) -> int:
    """One orch command in a workspace of the environment. A terminal as its input: the person (ORCH-2108)."""
    import pty

    e = env_of(a.env)
    if a.workspace not in e["workspaces"]:
        raise Stop(f"{a.env} has no workspace {a.workspace}; it has {', '.join(e['workspaces'])}.")
    master, slave = pty.openpty()
    try:
        return subprocess.run(["orch", *a.words], cwd=e["workspaces"][a.workspace]["path"], env=e["env"], stdin=slave).returncode
    except FileNotFoundError:
        raise Stop(f"{a.env} is ending. Start a new one: kit.sh start {e['area']}.") from None
    finally:
        os.close(slave)
        os.close(master)


def walk(words: list[str]) -> int:
    if not words or words[0] in ("-h", "--help"):
        return subprocess.run(["node", str(HERE / "walk.cjs"), "--help"]).returncode
    where = ["--design"] if words[0] == "design" else ["--env", str(root() / env_of(words[0])["name"] / "env.json")]
    return subprocess.run(["node", str(HERE / "walk.cjs"), *where, "--commit", commit(), *words[1:]]).returncode


def main(argv: list[str]) -> int:
    if argv[:1] == ["walk"]:  # its options are the walk helper's own
        return walk(argv[1:])
    ap = argparse.ArgumentParser(prog="kit.sh", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<command>")
    sub.add_parser("areas")
    sub.add_parser("parts").add_argument("area")
    p = sub.add_parser("start")
    p.add_argument("area")
    p.add_argument("--hours", type=float, default=3)
    sub.add_parser("list")
    p = sub.add_parser("orch")
    p.add_argument("env")
    p.add_argument("workspace")
    p.add_argument("words", nargs=argparse.REMAINDER)
    p = sub.add_parser("draft")
    p.add_argument("walk")
    p.add_argument("--by", required=True)
    p = sub.add_parser("join")
    p.add_argument("results")
    p.add_argument("--out", required=True)
    p = sub.add_parser("stop")
    p.add_argument("env", nargs="?")
    p.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "areas":
        for k, x in PARTS["areas"].items():
            n = sum(q["area"] == k for q in PARTS["parts"])
            print(f"{k}  {n:>2} parts  {x['start']:<10} {x['name']}")
        return 0
    if a.cmd == "parts":
        print(f"{a.area} {area_of(a.area)['name']}\nPasses when: {area_of(a.area)['pass']}")
        for q in PARTS["parts"]:
            if q["area"] == a.area:
                print(f"  {q['id']:<24} {q.get('open', 'by hand'):<28} {q['name']}")
        return 0
    if a.cmd == "draft":
        return results.draft_command(Path(a.walk), a.by, PARTS)
    if a.cmd == "join":
        return results.join_command(Path(a.results), Path(a.out), PARTS, commit())
    return {"start": start, "list": listing, "orch": orch, "stop": stop}[a.cmd](a)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (Stop, results.Bad) as x:
        print(x, file=sys.stderr)
        sys.exit(1)
