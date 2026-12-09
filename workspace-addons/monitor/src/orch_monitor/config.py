"""The [monitor] table of .orch/config.toml (contracts/addons/monitor/config.schema.json). Every key has a default;
a bad value is ignored with plain words in `orch monitor rules` (never a crash, R8.4).

    [monitor]
    every_s = 10                     # how often the loop looks (5 to 300 seconds)
    services = [                     # things that must answer; a service rule tells when one is down
      { name = "shop-preview", port = 8080 },
      { name = "guard", process = "guard\\.sh" },
    ]
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

DEFAULTS = {"every_s": 10, "services": []}
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,39}$")


def read(root: Path) -> tuple[dict, list[str]]:
    """(the clean table, problems in plain words)."""
    p = Path(root) / ".orch" / "config.toml"
    try:
        whole = tomllib.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError):
        return dict(DEFAULTS), ["The workspace's config.toml can not be read; Monitor uses its defaults."]
    t = whole.get("monitor") if isinstance(whole.get("monitor"), dict) else {}
    return clean(t)


def clean(t: dict) -> tuple[dict, list[str]]:
    out, bad = dict(DEFAULTS), []
    every = t.get("every_s", DEFAULTS["every_s"])
    if isinstance(every, int) and not isinstance(every, bool) and 5 <= every <= 300:
        out["every_s"] = every
    else:
        bad.append("monitor.every_s is a whole number of seconds from 5 to 300; using 10.")
    services = []
    for s in t.get("services", []) if isinstance(t.get("services", []), list) else []:
        if not isinstance(s, dict) or not NAME_RE.match(str(s.get("name", ""))):
            bad.append("A monitor service needs a name of lowercase letters and dashes.")
            continue
        port, proc = s.get("port"), s.get("process")
        ok_port = isinstance(port, int) and not isinstance(port, bool) and 1 <= port <= 65535
        ok_proc = isinstance(proc, str) and 0 < len(proc) <= 200
        if ok_proc:
            try:
                re.compile(proc)
            except re.error:
                ok_proc = False
        if not (ok_port or ok_proc):
            bad.append(f"Service {s['name']}: give a port (1-65535) or a process pattern.")
            continue
        services.append({"name": s["name"], **({"port": port} if ok_port else {}),
                         **({"process": proc} if ok_proc else {})})  # fmt: skip
    out["services"] = services[:50]
    return out, bad
