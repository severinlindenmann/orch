"""scripts/spare_session.sh runs one whole agent session on a spare Mac and brings its commits back (ORCH-4747).

The behaviour is tested by scripts/test-spare-session.sh with a stand-in for the extra-power command and a pretend
spare Mac in a temp folder; this runs it so CI keeps it green.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEST = ROOT / "scripts" / "test-spare-session.sh"
JOB_TEST = ROOT / "scripts" / "test-spare-job.sh"  # spare_job.sh: a job brief with the key from orch's key store


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs bash")
def test_spare_session_prompt_value_commits_and_cleanup(tmp_path: Path) -> None:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    r = subprocess.run(
        ["bash", str(TEST)],
        check=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip().endswith("test-spare-session: PASS")


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs bash")
def test_spare_job_key_from_the_key_store_log_and_exit_code(tmp_path: Path) -> None:
    """ORCH-5245: the key comes from `orch secret env`, is replaced in the log and is written nowhere."""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    r = subprocess.run(
        ["bash", str(JOB_TEST)],
        check=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip().endswith("test-spare-job: PASS")
