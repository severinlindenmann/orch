"""Read-only: time a few orch read commands in a workspace (clean env, like every other caller)."""
import os
import subprocess
import sys
import time

ws = sys.argv[1]
env = {"HOME": os.environ["HOME"], "PATH": os.environ["HOME"] + "/.local/bin:/usr/bin:/bin:/opt/homebrew/bin",
       "USER": os.environ.get("USER", ""), "TERM": "xterm-256color"}
cmds = [c.split() for c in sys.argv[2:]]
for c in cmds:
    t0 = time.time()
    r = subprocess.run(["orch", *c], cwd=ws, env=env, capture_output=True, text=True, timeout=300)
    print(f"{time.time() - t0:6.2f} s  rc={r.returncode}  {len(r.stdout):8d} bytes  orch {' '.join(c)}" + ("" if r.returncode == 0 else "  " + (r.stderr or r.stdout)[:150].replace("\n", " ")))
print("load", os.getloadavg())
