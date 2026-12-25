"""What an add-on adds to the text a run of a ticket starts with (manifest `ticket_text = true`, ORCH-4728).

`<the add-on's python> -m <run> ticket-text --json <ticket> [--again]` prints {"text": "<lines>"}. `--again`:
the same conversation goes on. The core names no add-on; one that fails, is slow or answers something else
adds nothing and never holds up a start. The text is data for the helper, never the person's words.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from orch import addons

TIMEOUT = 10.0
CAP = 1024  # bytes per add-on; cut at the last whole line that fits


def _cut(text: str) -> str:
    kept, used = [], 0
    for line in text.replace("\r\n", "\n").strip("\n").split("\n"):
        line = "".join(c for c in line if c.isprintable())
        used += len(line.encode("utf-8")) + 1
        if used > CAP:
            break
        kept.append(line)
    return "\n".join(kept).strip()


def lines(root: Path, tid: str, *, again: bool = False) -> list[str]:
    """One text per add-on that has something to say about this ticket."""
    out = []
    for name, m in sorted(addons.active_manifests(root).items()):
        if not m.get("ticket_text"):
            continue
        env = {**os.environ, "ORCH_ADDON": name, "ORCH_ROOT": str(root), "ORCH_BIN": addons.orch_bin()}
        argv = addons.command(m, "ticket-text", "--json", tid)  # an add-on from a link: its own Python
        try:
            r = subprocess.run(
                argv + (["--again"] if again else []),
                cwd=root,
                env=addons.addon_env(m, env),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=TIMEOUT,
            )
            data = json.loads(r.stdout.decode("utf-8")) if r.returncode == 0 else None
        except (subprocess.SubprocessError, OSError, ValueError):
            continue
        text = data.get("text") if isinstance(data, dict) else None
        if isinstance(text, str) and (text := _cut(text)):
            out.append(text)
    return out
