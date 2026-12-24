"""F6 speed job: where a few read commands spend their time (cProfile), in the seeded test workspace. Never committed.
usage (env from env.sh, cwd = workspace): $ORCH_PY prof.py review list --json"""

import cProfile
import io
import os
import pstats
import sys
import time

assert os.environ.get("ORCH_HOME_STRICT") == "1" and os.environ.get("T") and os.environ["ORCH_HOME"].startswith(os.environ["T"])
argv = sys.argv[1:]
from orch import cli  # noqa: E402

out = io.StringIO()
real = sys.stdout
pr = cProfile.Profile()
t0 = time.time()
sys.stdout = out
try:
    pr.enable()
    try:
        code = cli.main(argv)
    except SystemExit as e:
        code = e.code
    pr.disable()
finally:
    sys.stdout = real
took = time.time() - t0
s = io.StringIO()
st = pstats.Stats(pr, stream=s)
st.sort_stats("cumulative").print_stats(45)
text = s.getvalue()
home = os.environ["T"]
print(f"== orch {' '.join(argv)}: {took:.2f} s, rc={code}, {len(out.getvalue())} bytes out")
for line in text.splitlines():
    if "site-packages/orch" in line or "/orch/" in line or "{built-in" in line or "{method" in line or "subprocess" in line or "json" in line:
        print(line.replace(home, "~T")[:200])
s2 = io.StringIO()
pstats.Stats(pr, stream=s2).sort_stats("tottime").print_stats(14)
print("-- by own time")
for line in s2.getvalue().splitlines()[6:]:
    if line.strip():
        print(line.replace(home, "~T")[:200])
