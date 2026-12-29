"""Bugs found by reading (third round): each test fails on develop without its fix."""

import json

from conftest import jrun
from test_share import base, fake, folder  # noqa: F401 - the share fixtures (real sockets, the fake driver)


def test_a_record_with_no_folder_text_is_counted_as_unreadable_not_a_crash(cli, ws, fake):  # noqa: F811
    """A record fixed by hand with `"cwd": null` took `orch services list` (and the regular check) down with a
    TypeError; like every other broken record it is now left out and counted."""
    assert jrun(cli, "add", "Web", "--id", "web", "--", "python3", "-m", "http.server")[0] == 0
    assert jrun(cli, "add", "Api", "--id", "api", "--", "python3", "-m", "http.server")[0] == 0
    p = ws / ".orch/addons/services/services/web.json"
    rec = json.loads(p.read_text("utf-8"))
    rec["cwd"] = None
    p.write_text(json.dumps(rec), encoding="utf-8")
    code, out = jrun(cli, "list")
    assert code == 0, out
    assert [s["id"] for s in out["services"]] == ["api"]


def test_a_share_with_a_re_used_id_starts_with_an_empty_log(cli, ws, fake, base, folder):  # noqa: F811
    """`add` moves the log of a removed service with the same id aside (ORCH-1131); `share` did not, so the new
    share's log showed the lines of the removed one."""
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0, out
    sid = out["service"]["id"]
    log = ws / ".orch/addons/services/logs" / f"{sid}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("GET /old-secret-plan.pdf from the first share\n", encoding="utf-8")
    assert jrun(cli, "remove", sid)[0] == 0
    code, out = jrun(cli, "share", str(folder), "--ticket", "DM1-12")
    assert code == 0 and out["service"]["id"] == sid, out
    assert not log.exists() or "old-secret-plan" not in log.read_text("utf-8")
    kept = list((log.parent / "removed").glob(f"{sid}-*.log"))
    assert len(kept) == 1 and "old-secret-plan" in kept[0].read_text("utf-8")
