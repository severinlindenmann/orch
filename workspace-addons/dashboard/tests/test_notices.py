"""ORCH-3564 (FERN-50): a subagent's notice is one small card in the Chat, never a raw "You" message."""

import json
import time

import pytest

from orch_dashboard import notices, sessiontalk

SID = "0364ced3-ceac-463a-a68d-53a565d7e9df"

NOTICE = """<task-notification>
<task-id>abead45a137a7875a</task-id>
<tool-use-id>toolu_0155P4MX9PiEipTD9KBi4Y55</tool-use-id>
<output-file>/private/tmp/claude-502/x/tasks/abead45a137a7875a.output</output-file>
<status>completed</status>
<summary>Agent "Verify ADF slice" finished</summary>
<note>A task-notification fires each time this agent stops.</note>
<result>Report (also saved to `/private/tmp/x/verify-adf.md`):

**DEV factory dlh-da-chn-dev-adf01**
- Pipeline `Copy_Binary_MENDIX_to_Datahublz`: CONFIRMED.</result>
</task-notification>"""


def _same(s):
    return s


def test_claude_notice_becomes_the_card_fields():
    got = notices.parse(NOTICE)
    assert got["name"] == "Verify ADF slice"
    assert got["engine"] == "Claude" and got["state"] == "done"
    assert got["task"] == "abead45a137a7875a" and got["tool"] == "toolu_0155P4MX9PiEipTD9KBi4Y55"
    assert got["report"].startswith("Report (also saved to")
    assert got["report"].endswith("CONFIRMED.")
    assert got["file"].endswith(".output") and got["note"].startswith("A task-notification")


def test_teaser_is_plain_words_without_the_saved_to_line_or_markdown():
    t = notices.teaser(notices.parse(NOTICE)["report"])
    assert t == "DEV factory dlh-da-chn-dev-adf01 Pipeline Copy_Binary_MENDIX_to_Datahublz: CONFIRMED."
    assert len(notices.teaser("word " * 200)) == notices.TEASER


@pytest.mark.parametrize(
    "status,state",
    [
        ("completed", "done"),
        ("failed", "failed"),
        ("killed", "failed"),
        ("stopped", "stopped"),
        ("running", "running"),
        ("timed_out", "stopped"),
        ("", "done"),
    ],
)
def test_status_words(status, state):
    assert notices.state_of(status) == state


def test_failed_notice_without_report_says_the_summary():
    got = notices.parse(
        "<task-notification><task-id>b77e</task-id><status>failed</status>"
        '<summary>Agent "Codex review" failed: could not write the report file</summary></task-notification>'
    )
    assert got["state"] == "failed" and got["name"] == "Codex review"
    assert "could not write" in got["report"]


@pytest.mark.parametrize(
    "text",
    ["hello", "<task-notification>no ids here</task-notification>", "", None, "x <task-notification>"],
)
def test_other_text_is_no_notice(text):
    assert notices.parse(text) is None


def test_a_report_that_quotes_tags_and_a_cut_notice_keep_their_words():
    q = notices.parse("<task-notification><task-id>a</task-id><result>use <result>x</result> here</result>")
    assert q["report"] == "use <result>x</result> here"
    cut = notices.parse("<task-notification><task-id>a</task-id><result>half a rep")
    assert cut["report"] == "half a rep"


def test_one_card_per_task_a_second_notice_updates_it():
    cards = []
    notices.merge(cards, notices.parse(NOTICE), "2026-12-09T10:38:00Z", _same)
    again = notices.parse(NOTICE.replace("completed", "failed"))
    notices.merge(cards, again, "2026-12-09T10:50:00Z", _same)
    assert len(cards) == 1
    c = notices.finish(cards)[0]
    assert c["state"] == "failed" and c["at"] == "2026-12-09T10:38:00Z" and c["end"] == "2026-12-09T10:50:00Z"
    assert c["tech"]["task"] == "abead45a137a7875a"


def test_running_card_for_a_launch_without_its_notice_yet():
    cards = []
    now = 1_765_276_000.0
    notices.running(
        cards,
        {
            "toolu_new": {"what": "Verify ADF slice (PROD)", "since": now - 178},
            "toolu_old": {"what": "Lost", "since": now - 5 * 3600},
        },
        _same,
        now=now,
    )
    out = notices.finish(cards)
    assert [c["name"] for c in out] == ["Verify ADF slice (PROD)"]
    assert out[0]["state"] == "running" and out[0]["since"] == notices.iso(now - 178)


def test_report_has_secrets_hidden_then_is_cut():
    fields = dict(notices.parse(NOTICE), report="key sk-live " + "x" * (notices.REPORT + 50))
    c = notices.card(fields, None, lambda s: s.replace("sk-live", "[hidden]"))
    assert c["text"].startswith("key [hidden]") and len(c["text"]) == notices.REPORT


# --- the Chat's conversation (GET /api/talk/<ticket>) ---------------------------------------------------------


class _NoKeys:
    def hide_text(self, s):
        return s


@pytest.fixture(autouse=True)
def _no_stored_keys(monkeypatch):
    from orch import phone_results

    monkeypatch.setattr(phone_results, "value_hider", lambda root: _NoKeys())


def _conv(tmp_path, monkeypatch, rows):
    from orch import tickets

    d = tmp_path / "claude" / "projects" / "-ws"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{SID}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    ticket = {
        "id": "t_abcdef",
        "sessions": [{"agent": "claude", "id": SID, "last_used": "2026-12-09T10:00:00Z"}],
    }
    monkeypatch.setattr(tickets, "load", lambda root, tid: ticket)


def _launch(tool, what, at):
    return [
        {
            "type": "assistant",
            "timestamp": at,
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": tool,
                        "name": "Agent",
                        "input": {"description": what, "prompt": "go", "run_in_background": True},
                    }
                ]
            },
        },
        {
            "type": "user",
            "timestamp": at,
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tool,
                        "content": "Async agent launched successfully.",
                    }
                ]
            },
        },
    ]


def test_talk_shows_the_notice_as_a_card_at_its_launch_not_as_you(tmp_path, monkeypatch):
    sessiontalk._CACHE.clear()
    _conv(
        tmp_path,
        monkeypatch,
        [
            {
                "type": "assistant",
                "timestamp": "2026-12-09T10:32:00Z",
                "message": {"content": [{"type": "text", "text": "I started two subagents."}]},
            },
            *_launch("toolu_0155P4MX9PiEipTD9KBi4Y55", "Verify ADF slice", "2026-12-09T10:32:05Z"),
            *_launch("toolu_prod", "Verify ADF slice (PROD)", notices.iso(time.time() - 60)),
            {"type": "user", "timestamp": "2026-12-09T10:44:00Z", "message": {"content": NOTICE}},
            {
                "type": "assistant",
                "timestamp": "2026-12-09T10:47:00Z",
                "message": {"content": [{"type": "text", "text": "DEV is confirmed."}]},
            },
        ],
    )
    d = sessiontalk.talk(tmp_path, "t_abcdef")
    assert not any(t["w"] == "y" for t in d["turns"]), "the notice is not your message"
    cards = [t for t in d["turns"] if t["w"] == "n"]
    done = next(c for c in cards if c["state"] == "done")
    assert done["name"] == "Verify ADF slice" and done["at"] == "2026-12-09T10:32:05Z"
    assert done["end"] == "2026-12-09T10:44:00Z" and "CONFIRMED" in done["text"]
    run = [c for c in cards if c["state"] == "running"]
    assert [c["name"] for c in run] == ["Verify ADF slice (PROD)"]
    assert "_keys" not in done


def test_background_command_notice_has_a_clean_name_no_engine_and_fails_on_an_error_code():
    ok = notices.parse(
        "<task-notification><task-id>b1</task-id><tool-use-id>toolu_9</tool-use-id><status>completed</status>"
        '<summary>Background command "Run the tests" completed (exit code 0)</summary></task-notification>'
    )
    assert ok["name"] == "Run the tests" and ok["engine"] == "" and ok["state"] == "done"
    bad = notices.parse(
        "<task-notification><task-id>b2</task-id><status>completed</status>"
        '<summary>Background command "Run the tests" completed (exit code 1)</summary></task-notification>'
    )
    assert bad["state"] == "failed"


def test_running_and_finished_card_of_one_launch_share_the_key_and_an_empty_report_keeps_the_words():
    run = []
    notices.running(
        run,
        {"toolu_0155P4MX9PiEipTD9KBi4Y55": {"what": "x", "since": 1_765_276_000.0}},
        _same,
        now=1_765_276_100.0,
    )
    done = []
    notices.merge(done, notices.parse(NOTICE), "2026-12-09T10:38:00Z", _same)
    assert notices.finish(run)[0]["key"] == notices.finish(done)[0]["key"] == "toolu_0155P4MX9PiEipTD9KBi4Y55"
    empty = notices.parse(NOTICE.replace(notices.parse(NOTICE)["report"], ""))
    notices.merge(done, empty, "2026-12-09T10:50:00Z", _same)
    assert "CONFIRMED" in notices.finish(done)[0]["text"]
