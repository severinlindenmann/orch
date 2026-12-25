"""ORCH-3273: what a helper did, step by step, read from its saved conversation (Claude, Codex)."""

import json
import os
from pathlib import Path

import pytest

from orch import adapters, addons, session_steps

ADDONS = Path(__file__).resolve().parents[2] / "workspace-addons"

SID = "0364ced3-ceac-463a-a68d-53a565d7e9df"
CODEX = "01a177e2-18c5-7bd0-91c0-2ac95c9f348e"
PR = "https://github.com/acme/app/pull/33"
TF = ".orch/tickets/t_abc123/artifacts"


@pytest.fixture(autouse=True)
def _shipped_addons_installed(monkeypatch):
    """The Chat's add-on notes come from the installed add-ons' manifests (ORCH-3365): the shipped ones."""
    monkeypatch.setattr(addons, "discover", _shipped)
    monkeypatch.setitem(session_steps._NOTES, "at", float("-inf"))


def _shipped():
    """The manifests in this repo's workspace-addons/ (read with orch's own parser)."""
    return {n: addons.folder_manifest(ADDONS / n) for n in ("lessons", "pull-requests", "usage")}


def _claude_file(tmp_path, rows, raw_tail=""):
    d = tmp_path / "c" / "projects" / "-ws"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{SID}.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in rows) + "\n" + raw_tail, encoding="utf-8")
    return f, {"CLAUDE_CONFIG_DIR": str(tmp_path / "c"), "HOME": str(tmp_path)}


def _use(cid, name, inp, at="2026-12-06T10:00:00Z"):
    return {
        "type": "assistant",
        "timestamp": at,
        "uuid": "a-" + cid,
        "message": {"content": [{"type": "tool_use", "id": cid, "name": name, "input": inp}]},
    }


def _res(cid, text, err=False, at="2026-12-06T10:00:01Z", image=False):
    content = [{"type": "text", "text": text}] + ([{"type": "image", "source": {}}] if image else [])
    return {
        "type": "user",
        "timestamp": at,
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": cid, "content": content, "is_error": err}]
        },
    }


def _say(text, at="2026-12-06T10:00:09Z", uid="t1"):
    return {
        "type": "assistant",
        "timestamp": at,
        "uuid": uid,
        "message": {"content": [{"type": "text", "text": text}]},
    }


def _read(tmp_path, rows, raw_tail=""):
    session_steps._FILES.clear()
    _, env = _claude_file(tmp_path, rows, raw_tail)
    return session_steps.read("claude", SID, env)


def _steps(h):
    return [i for i in h["items"] if i["t"] == "step"]


def test_claude_steps_with_results_and_outcome(tmp_path):
    h = _read(
        tmp_path,
        [
            {"type": "user", "timestamp": "2026-12-06T09:59:00Z", "message": {"content": "Open the PR"}},
            _use("c1", "Bash", {"command": "cd /ws && gh pr create --fill", "description": "Open PR"}),
            _res("c1", "Creating pull request\n" + PR + "\n"),
            _use("c2", "Bash", {"command": "uv run python -m pytest -q tests/test_a.py"}),
            _res(
                "c2",
                "Exit code 1\n..F\nFAILED tests/test_a.py::test_x - boom\n1 failed, 2 passed in 0.31s",
                err=True,
            ),
            _use("c3", "Bash", {"command": "gh pr list"}),
            _res("c3", "33  " + "https://github.com/acme/app/pull/34" + "\n"),
            _use("c4", "Edit", {"file_path": "/ws/a.py", "old_string": "x\ny", "new_string": "z"}),
            _res("c4", "ok"),
            _say("Done: the pull request is open."),
        ],
    )
    assert h["found"] and not h["cut"]
    kinds = [i["t"] for i in h["items"]]
    assert kinds == ["turn", "step", "step", "step", "step", "turn"]
    pr, test, lst, edit = _steps(h)
    assert pr["words"] == "Ran gh pr create" and pr["state"] == "ok"
    assert pr["found"] == [{"kind": "pr", "url": PR}]
    assert test["words"] == "Ran pytest" and test["state"] == "failed" and test["exit"] == 1
    assert test["test"] == {"passed": 2, "failed": 1, "names": ["tests/test_a.py::test_x"]}
    assert lst["found"] == []  # a list only names pull requests it did not make: no card
    assert edit["words"] == "Edited a.py" and edit["plus"] == 1 and edit["minus"] == 2


def test_links_previews_and_ticket_files(tmp_path):
    h = _read(
        tmp_path,
        [
            _use("p1", "Bash", {"command": "orch publish " + TF + "/page.html"}),
            _res("p1", "Shared: https://publish.example.org/f/abc#k=xyz\n"),
            _use("p2", "Bash", {"command": "orch services share " + TF}),
            _res("p2", "Open http://127.0.0.1:8789/index.html\n"),
            _use("p3", "Bash", {"command": "orch check done t_abc123 c1 --file /tmp/x.png"}),
            _res("p3", "Evidence copied: .orch/tickets/t_abc123/evidence/x.png (3 KB)\n"),
            _use("p4", "Bash", {"command": f"cat {TF}/notes.md"}),
            _res("p4", "hello"),
            _use("p5", "Read", {"file_path": f"/ws/{TF}/shot-1280.png"}),
            _res("p5", "", image=True),
            _use("p6", "Write", {"file_path": f"/ws/{TF}/draft.html", "content": "<p>a</p>"}),
            _res("p6", "File created"),
            _use("p7", "Bash", {"command": "cp /etc/hosts ../../outside.txt && echo https://example.org/x"}),
            _res("p7", "https://example.org/x"),
        ],
    )
    pub, share, done, cat, look, write, cp = _steps(h)
    assert pub["found"] == [{"kind": "link", "url": "https://publish.example.org/f/abc#k=xyz"}]
    assert share["found"] == [{"kind": "preview", "url": "http://127.0.0.1:8789/index.html"}]
    assert done["found"] == [{"kind": "file", "ticket": "t_abc123", "where": "evidence", "name": "x.png"}]
    assert cat["found"] == []  # a file only read is no result
    assert look["found"] == [
        {"kind": "file", "ticket": "t_abc123", "where": "artifacts", "name": "shot-1280.png"}
    ]
    assert write["found"][0]["name"] == "draft.html" and write["words"] == "Wrote draft.html"
    assert cp["found"] == []  # outside the ticket's folder, and a link no orch command printed


def test_output_is_cut_escape_codes_stripped_and_running_or_unknown(tmp_path):
    big = "\n".join(f"\x1b[32mline {i}\x1b[0m" for i in range(100))
    h = _read(
        tmp_path,
        [
            _use("a1", "Bash", {"command": "make"}),
            _res("a1", big),
            _use("a2", "Bash", {"command": "sleep 1"}),  # never answered, the helper went on
            _say("Moving on.", uid="t2"),
            _use("a3", "Bash", {"command": "npm test"}),  # the newest: still running
        ],
    )
    a1, a2, a3 = _steps(h)
    assert "\x1b" not in a1["out"] and a1["out_lines"] == 100
    shown = a1["out"].splitlines()
    assert shown[0] == "line 0" and shown[-1] == "line 99" and "60 lines not shown" in shown[20]
    assert a2["state"] == "unknown" and a3["state"] == "running" and a3["words"] == "Ran npm test"


def test_parallel_calls_broken_and_unfinished_lines(tmp_path):
    rows = [
        {
            "type": "assistant",
            "timestamp": "t",
            "message": {
                "content": [
                    {"type": "tool_use", "id": "x1", "name": "Read", "input": {"file_path": "/a/b.py"}},
                    {"type": "tool_use", "id": "x2", "name": "Grep", "input": {"pattern": "foo"}},
                ]
            },
        },
        _res("x2", "found"),
        _res("x1", "content"),
        _res("nobody", "an answer whose call is not in the file"),
    ]
    session_steps._FILES.clear()
    f, env = _claude_file(tmp_path, rows, raw_tail='{"broken\n{"type": "assistant", "message": {"cont')
    h = session_steps.read("claude", SID, env)
    a, b = _steps(h)
    assert (a["words"], a["state"], b["words"], b["state"]) == ("Read b.py", "ok", "Searched for foo", "ok")
    # the unfinished last line is read once it is whole, from where the last read stopped
    with f.open("a", encoding="utf-8") as fh:
        fh.write('ent": [{"type": "text", "text": "All read."}]}}\n')
    h = session_steps.read("claude", SID, env)
    assert h["items"][-1]["t"] == "turn" and h["items"][-1]["text"] == "All read."
    assert len(_steps(h)) == 2


def test_big_file_reads_only_the_newest_part(tmp_path, monkeypatch):
    monkeypatch.setattr(session_steps, "MAX_BYTES", 4000)
    rows = [_say(f"old {i} " + "x" * 200, uid=f"o{i}") for i in range(50)] + [_say("newest", uid="n")]
    h = _read(tmp_path, rows)
    assert h["cut"] is True and h["items"][-1]["text"] == "newest"
    assert all(i["text"].startswith(("old", "newest")) for i in h["items"])  # whole records only
    assert len(h["items"]) < 51


def test_replaced_file_is_read_again(tmp_path):
    h = _read(tmp_path, [_say("first", uid="a"), _say("second", uid="b")])
    assert len(h["items"]) == 2
    f, env = _claude_file(tmp_path, [_say("other", uid="c")])
    h = session_steps.read("claude", SID, env)
    assert [i["text"] for i in h["items"]] == ["other"]


def test_sidechain_and_meta_are_left_out(tmp_path):
    side = _use("s1", "Bash", {"command": "ls"})
    side["isSidechain"] = True
    h = _read(
        tmp_path, [side, _res("s1", "x"), {"type": "user", "isMeta": True, "message": {"content": "meta"}}]
    )
    assert h["items"] == []


def test_the_tools_own_interrupted_line_is_no_turn(tmp_path):
    """A Stop: the step is there (failed), and the tool's "[Request interrupted by user ...]" line is not a
    turn of the person in the Chat."""
    h = _read(
        tmp_path,
        [
            _use("c1", "Bash", {"command": "sleep 45"}),
            _res("c1", "[Request interrupted by user for tool use]", err=True),
            {
                "type": "user",
                "timestamp": "2026-12-06T10:00:02Z",
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}],
                },
            },
            {"type": "user", "message": {"role": "user", "content": "Try the short one"}},
        ],
    )
    assert [i["text"] for i in h["items"] if i["t"] == "turn"] == ["Try the short one"]
    assert [s["state"] for s in _steps(h)] == ["failed"]


def test_codex_calls_and_outputs(tmp_path):
    d = tmp_path / "x" / "sessions" / "2026" / "12" / "06"
    d.mkdir(parents=True)

    def item(p, at="2026-12-06T10:00:00Z"):
        return {"type": "response_item", "timestamp": at, "payload": p}

    rows = [
        {"type": "session_meta", "payload": {}},
        item({"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix it"}]}),
        item(
            {
                "type": "function_call",
                "name": "shell",
                "call_id": "k1",
                "arguments": json.dumps({"command": ["bash", "-lc", "cargo test"]}),
            }
        ),
        item(
            {
                "type": "function_call_output",
                "call_id": "k1",
                "output": json.dumps(
                    {
                        "output": "test result: FAILED. 4 passed; 1 failed; 0 ignored",
                        "metadata": {"exit_code": 101},
                    }
                ),
            }
        ),
        item(
            {
                "type": "custom_tool_call",
                "call_id": "k2",
                "name": "apply_patch",
                "input": "*** Begin Patch\n*** Update File: src/a.rs\n@@\n-old\n+new\n+more\n*** End Patch",
            }
        ),
        item({"type": "custom_tool_call_output", "call_id": "k2", "output": "Exit code: 0\nOutput:\nDone"}),
        item(
            {
                "type": "custom_tool_call",
                "call_id": "k3",
                "name": "exec",
                "input": 'text(await tools.exec_command({cmd:"gh pr create --fill"}))',
            }
        ),
        item(
            {
                "type": "custom_tool_call_output",
                "call_id": "k3",
                "output": [{"type": "input_text", "text": '{"exit_code":0,"output":"' + PR + '\\n"}'}],
            }
        ),
        item(
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Fixed."}]}
        ),
    ]
    (d / f"rollout-2026-12-06T10-00-00-{CODEX}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    session_steps._FILES.clear()
    h = session_steps.read("codex", CODEX, {"CODEX_HOME": str(tmp_path / "x"), "HOME": str(tmp_path)})
    assert [i["t"] for i in h["items"]] == ["turn", "step", "step", "step", "turn"]
    cargo, patch, gh = _steps(h)
    assert cargo["words"] == "Ran cargo test" and cargo["state"] == "failed" and cargo["exit"] == 101
    assert cargo["test"]["passed"] == 4 and cargo["test"]["failed"] == 1
    assert (
        patch["words"] == "Edited a.rs"
        and patch["plus"] == 2
        and patch["minus"] == 1
        and patch["state"] == "ok"
    )
    assert gh["words"] == "Ran gh pr create" and gh["found"] == [{"kind": "pr", "url": PR}]


def test_command_words_say_what_ran(tmp_path):
    s = {"found": []}
    for cmd, words in [
        ("cd /x && git push -u origin feat/a", "Ran git push"),
        ("FOO=1 env -i HOME=/t uv run python -m pytest -q", "Ran pytest"),
        ("# look first\nls -la", "Ran ls"),
        ('orch ask t_x "Plan ready && go" --option A', "Asked you a question on the ticket"),  # ORCH-3275
        ("for f in a b; do echo $f; done", "Ran a small script"),
        ("node --test tests/a.test.js", "Ran node --test"),
        ("cat > a.txt <<'EOF'\ngh pr create\nEOF", "Ran cat"),
    ]:
        session_steps._shell(s, cmd)
        assert s["words"] == words, cmd


def test_missing_file_is_not_found(tmp_path):
    session_steps._FILES.clear()
    assert session_steps.read("claude", SID, {"CLAUDE_CONFIG_DIR": str(tmp_path / "none")})["found"] is False


def test_labels_are_cut_at_white_space_never_inside_a_word(tmp_path):
    """A label is cut before the scrub runs on it later: never inside a word (a key cut in two is no key)."""
    pattern = "a " * 30 + "ghp_" + "a1B2c3D4e5" * 4
    h = _read(tmp_path, [_use("g1", "Grep", {"pattern": pattern}), _res("g1", "")])
    (s,) = _steps(h)
    assert s["words"].endswith("…") and "ghp_" not in s["words"]


def test_file_written_again_in_place_is_read_again(tmp_path):
    """Same file (same inode), written again from the start with the same or more bytes: read anew."""
    h = _read(tmp_path, [_say("first answer", uid="a")])
    f, env = _claude_file(tmp_path, [_say("first answer", uid="a")])
    with f.open("r+", encoding="utf-8") as fh:  # in place: the inode stays
        fh.write(
            "\n".join(json.dumps(r) for r in [_say("other answer", uid="b"), _say("more", uid="c")]) + "\n"
        )
    st = f.stat()
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    h = session_steps.read("claude", SID, env)
    assert [i["text"] for i in h["items"]] == ["other answer", "more"]


def test_codex_plain_exit_code_and_a_command_still_running(tmp_path):
    d = tmp_path / "x" / "sessions" / "2026" / "12" / "06"
    d.mkdir(parents=True)

    def item(p):
        return {"type": "response_item", "timestamp": "2026-12-06T10:00:00Z", "payload": p}

    def call(cid, cmd):
        return item(
            {
                "type": "function_call",
                "name": "exec_command",
                "call_id": cid,
                "arguments": json.dumps({"cmd": cmd}),
            }
        )

    rows = [
        {"type": "session_meta", "payload": {}},
        call("k1", "make lint"),
        item(
            {
                "type": "function_call_output",
                "call_id": "k1",
                "output": "Chunk ID: 1\nWall time: 0.2 seconds\nProcess exit code: 1\nOutput:\nlint failed",
            }
        ),
        call("k2", "npm run dev"),
        item(
            {
                "type": "function_call_output",
                "call_id": "k2",
                "output": "Chunk ID: 2\nWall time: 10 seconds\n"
                "Process running with session ID 4711\nOutput:\nready",
            }
        ),
    ]
    (d / f"rollout-2026-12-06T10-00-00-{CODEX}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8"
    )
    session_steps._FILES.clear()
    h = session_steps.read("codex", CODEX, {"CODEX_HOME": str(tmp_path / "x"), "HOME": str(tmp_path)})
    lint, dev = _steps(h)
    assert lint["state"] == "failed" and lint["exit"] == 1 and "lint failed" in lint["out"]
    assert dev["state"] == "running"


# ---- ORCH-3275: what kind of step it was, for the Chat's own widgets ----


def _notes(tmp_path, pairs):
    rows = []
    for i, (inp, out, err) in enumerate(pairs):
        cid = f"toolu_{i:04d}"
        name = inp.pop("_tool", "Bash")
        rows += [_use(cid, name, inp), _res(cid, out, err)]
    rows.append(_say("done"))
    notes = [dict(s["note"]) if s.get("note") else None for s in _steps(_read(tmp_path, rows))]
    for n in notes:
        assert n is None or isinstance(n.pop("src", ""), str)  # the whole text the dashboard scrubs first
    return notes


def test_orch_said_no_is_picked_with_its_reason(tmp_path):
    n = _notes(
        tmp_path,
        [
            (
                {"command": 'orch ticket summary t_abc123 "x" 2>&1 | tail -1'},
                "Refused: A summary is at most 200 characters.",
                False,
            ),
            (
                {"command": "ssh root@prod uptime"},
                "prod is a protected machine (production). A helper does not connect.",
                True,
            ),
            ({"command": "grep Refused: notes.md"}, "Refused: words in a file", False),
        ],
    )
    assert n[0] == {"kind": "refused", "why": "A summary is at most 200 characters."}
    assert n[1]["kind"] == "refused" and n[1]["why"].startswith("prod is a protected machine")
    assert n[2] is None  # not an orch command: a file that holds the word is no refusal


def test_ticket_handover_and_changes(tmp_path):
    n = _notes(
        tmp_path,
        [
            ({"command": 'orch ticket summary t_abc123 "All done, two left."'}, "Next: ...", False),
            (
                {"command": 'orch ticket new "Map of the picks" --parent t_abc123'},
                "Made ORCH-71 [t_zzzzzz1]",
                False,
            ),
            ({"command": "orch ticket status ORCH-60 done"}, "ORCH-60 is in Review now.", False),
            ({"command": 'orch answer ORCH-61 q2 "Start work"'}, "Answered q2.", False),
            ({"command": 'orch relay send Management "Are the records right?"'}, "Sent.", False),
            (
                {"command": 'orch lessons add "Run the deploy from the run card" --ticket t_abc123'},
                "Saved.",
                False,
            ),
            ({"command": "orch secret scan --file r.md"}, "", False),
            ({"command": "orch secret scan --file r.md"}, "Exit code 2\nlooks like a key", True),
        ],
    )
    assert n[0] == {"kind": "handover", "ticket": "t_abc123"}
    assert n[1] == {"kind": "ticket", "what": "made", "title": "Map of the picks", "ticket": "ORCH-71"}
    assert n[2] == {"kind": "ticket", "what": "moved", "ticket": "ORCH-60", "to": "done"}
    assert n[3] == {"kind": "ticket", "what": "answered", "ticket": "ORCH-61"}
    assert n[4] == {"kind": "sent", "to": "Management"}
    assert n[5] == {"kind": "lesson", "text": "Run the deploy from the run card"}
    assert n[6] == {"kind": "secret", "ok": True}
    assert n[7] == {"kind": "secret", "ok": False}


def test_usage_block_and_push(tmp_path):
    n = _notes(
        tmp_path,
        [
            ({"command": "orch usage ask Reviews"}, "Room: yes, Claude API credit", False),
            ({"command": "orch usage ask Reviews"}, "No room for Reviews today (limit 5 reached).", False),
            (
                {"command": "git push -u origin feat/picks"},
                "To github.com:a/b.git\n * [new branch]      feat/picks -> feat/picks",
                False,
            ),
            (
                {"command": "git push"},
                "To github.com:a/b.git\n   1e18e4f..9a8b7c6  feat/picks -> feat/picks",
                False,
            ),
            ({"command": "git push"}, "Everything up-to-date", False),
            ({"command": f"orch pull-requests queue add {PR} --ticket t_abc123"}, "In line.", False),
            ({"command": f"orch pull-requests queue add {PR}"}, "Exit code 2\nnot queued: draft", True),
            ({"command": f"orch pull-requests queue remove {PR}"}, "Out of line.", False),
        ],
    )
    assert n[7] == {"kind": "unqueued", "url": PR}
    assert n[5] == {"kind": "queued", "url": PR}
    assert n[6] is None  # exit 2: not in line
    assert n[0] is None
    assert n[1] == {"kind": "usage", "why": "No room for Reviews today (limit 5 reached)."}
    assert n[2] == {"kind": "push", "branch": "feat/picks", "new": True}
    assert n[3] == {"kind": "push", "branch": "feat/picks"}
    assert n[4] is None


def test_second_opinion_findings_and_fixed_by_a_later_edit(tmp_path):
    review = "\n".join(
        [
            "Findings:",
            "1. **High** - deploy.py:12 runs the deploy even when the build failed",
            "2. [Medium] The nightly run has no lock, two could overlap",
            "- Low: a comment names the wrong folder",
            "Overall fine.",
        ]
    )
    n = _notes(
        tmp_path,
        [
            (
                {"command": "git diff origin/develop... | codex exec --skip-git-repo-check 'Review it'"},
                review,
                False,
            ),
            (
                {"_tool": "Edit", "file_path": "/w/src/deploy.py", "old_string": "a", "new_string": "b"},
                "ok",
                False,
            ),
        ],
    )
    r = n[0]
    assert r["kind"] == "review" and r["by"] == "Codex"
    assert [f["sev"] for f in r["findings"]] == ["high", "medium", "low"]
    assert r["findings"][0]["file"] == "deploy.py" and r["findings"][0]["fixed"] is True
    assert "fixed" not in r["findings"][1]


def test_who_gave_the_second_opinion_comes_from_the_adapters():
    r = session_steps._reviewer
    assert r("python3 scripts/openai-api-run.py --prompt x") == "OpenAI API credit"
    assert r("orch review --base develop") == "orch review"
    assert r("git diff | grep exec") is None
    for name in adapters.builtin_names():
        if name != "generic":
            assert r(f"git diff | {name} exec 'Review it'") == adapters.load(name)["label"]


def test_an_answer_carries_what_it_cost_at_list_price(tmp_path):
    def msg(mid, blocks, out=1000):
        return {
            "type": "assistant",
            "timestamp": "2026-12-06T10:00:00Z",
            "uuid": "u-" + mid + str(len(blocks)),
            "message": {
                "id": mid,
                "model": "claude-opus-5-5",
                "usage": {"input_tokens": 1000, "cache_read_input_tokens": 10000, "output_tokens": out},
                "content": blocks,
            },
        }

    tool = [{"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}}]
    rows = [
        msg("m1", tool),
        msg("m1", tool),  # the same message again (one event per block): counted once
        _res("toolu_1", "a"),
        msg("m2", [{"type": "text", "text": "Done."}]),
        msg("m3", [{"type": "text", "text": "And more."}], out=0),
    ]
    turns = [i for i in _read(tmp_path, rows)["items"] if i["t"] == "turn"]
    # each message: 1000 in x $4 + 10000 cache read x $0.20 + 1000 out x $20 per million = $0.026
    assert turns[0]["cost"] == 0.052 and turns[0]["model"] == "opus"
    assert turns[1]["cost"] == 0.006


def test_addon_notes_come_from_the_manifest_not_the_core(tmp_path, monkeypatch):
    """ORCH-3365: without the add-on installed its commands get no note; a manifest's chat_notes give one."""
    cmds = [
        ({"command": f"orch pull-requests queue add {PR}"}, "In line.", False),
        ({"command": 'orch lessons add "Deploy from the run card"'}, "Saved.", False),
        ({"command": "orch usage ask Reviews"}, "No room for Reviews today.", True),
    ]
    monkeypatch.setattr(addons, "discover", dict)
    monkeypatch.setattr(addons, "bundled_manifests", dict)  # neither installed nor shipped
    monkeypatch.setitem(session_steps._NOTES, "at", float("-inf"))
    assert _notes(tmp_path, [(dict(i), o, e) for i, o, e in cmds]) == [None, None, None]
    monkeypatch.setattr(addons, "bundled_manifests", _shipped)  # shipped, not installed here: same notes
    monkeypatch.setitem(session_steps._NOTES, "at", float("-inf"))
    n = _notes(tmp_path, [(dict(i), o, e) for i, o, e in cmds])
    assert [x and x["kind"] for x in n] == ["queued", "lesson", "usage"]
    monkeypatch.setattr(addons, "bundled_manifests", dict)
    m = _shipped()
    shop = {"name": "shop", "chat_notes": [{"args": ["order"], "kind": "ordered", "take": "text"}]}
    monkeypatch.setattr(addons, "discover", lambda: {**m, "shop": shop})
    monkeypatch.setitem(session_steps._NOTES, "at", float("-inf"))
    cmds.append(({"command": "orch shop order --qty 2 lamp"}, "Ordered.", False))
    n = _notes(tmp_path, [(dict(i), o, e) for i, o, e in cmds])
    assert n == [
        {"kind": "queued", "url": PR},
        {"kind": "lesson", "text": "Deploy from the run card"},
        {"kind": "usage", "why": "No room for Reviews today."},
        {"kind": "ordered", "text": "lamp"},
    ]


def test_a_queued_pull_request_counts_as_named(tmp_path):
    rows = [_use("c1", "Bash", {"command": f"orch pull-requests queue add {PR}"}), _res("c1", "In line.")]
    (s,) = _steps(_read(tmp_path, rows + [_say("done")]))
    assert {"kind": "pr", "url": PR} in s["found"]


@pytest.mark.parametrize(
    "row",
    [
        {"args": ["ask"], "kind": "push", "take": "text"},  # a core kind
        {"args": ["ask"], "kind": "x", "take": "text"},
        {"args": ["ask"], "kind": "room", "take": "line"},  # line without its words
        {"args": ["ask"], "kind": "room", "take": "url", "line": "No room"},
        {"args": [], "kind": "room", "take": "text"},
        {"args": ["ask"], "kind": "room", "take": "all"},
        {"args": ["ask"], "kind": "room", "take": "text", "run": "rm"},
    ],
)
def test_a_bad_chat_notes_entry_refuses_the_addon(row):
    with pytest.raises(addons.Refused):
        addons._check_chat_notes({"chat_notes": [row]})


def test_an_edit_keeps_what_it_changed_and_a_web_read_its_address(tmp_path):
    """ORCH-4589: the Chat's Files and links shows "See change" and the pages the helper read."""
    edit = {
        "file_path": "/w/forms/signup.js",
        "old_string": "to: 'office'",
        "new_string": "to: 'support'\n// ok",
    }
    multi = {
        "file_path": "/w/a.py",
        "edits": [{"old_string": "x", "new_string": "y"}, {"old_string": "", "new_string": "z"}],
    }
    h = _read(
        tmp_path,
        [
            _use("e1", "Edit", edit),
            _res("e1", "ok"),
            _use("e2", "MultiEdit", multi),
            _res("e2", "ok"),
            _use("w1", "Write", {"file_path": "/w/notes.md", "content": "# Hi\nthere"}),
            _res("w1", "ok"),
            _use("f1", "WebFetch", {"url": "https://docs.example.org/forms/mail?x=1", "prompt": "read"}),
            _res("f1", "page text"),
            _use("f2", "WebFetch", {"url": "javascript:alert(1)", "prompt": "read"}),
            _res("f2", "no"),
            _say("Done."),
        ],
    )
    e, m, w, f, bad = _steps(h)
    assert e["path"] == "/w/forms/signup.js"
    assert e["change"] == "- to: 'office'\n+ to: 'support'\n+ // ok"
    assert m["change"] == "- x\n+ y\n@@\n+ z"
    assert w["change"] == "+ # Hi\n+ there"
    assert f["url"] == "https://docs.example.org/forms/mail?x=1"
    assert "url" not in bad


def test_a_huge_change_is_cut_at_white_space():
    big = "word " * (session_steps.KEEP // 2)
    c = session_steps._change([("", big)])
    assert len(c) <= session_steps.KEEP + 1 and c.endswith("…")
