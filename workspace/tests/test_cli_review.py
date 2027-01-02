"""`orch ask` with a card, and `orch review` list, answer, wait, link (the person is the --by name)."""

import json
from datetime import UTC, datetime

import pytest

from orch import net, review, runs_live, tickets

ME = "human:pat"
_REAL_RESUME = runs_live.resume_after_answer  # conftest stubs both in every test (no agent is started)
_REAL_RESUME_SOON = runs_live.resume_soon


@pytest.fixture
def clock(monkeypatch):
    """One held local clock for what a history line stamps (tickets.now) and what `when` compares it with
    (ORCH-1183: a test that crossed midnight between the accept and the look read 'yesterday 23:59').
    Call it with a local time to move the clock."""
    held = {}

    def at(local: str):
        held["t"] = datetime.fromisoformat(local).astimezone()

    at("2026-11-21T12:00:00")
    monkeypatch.setattr(tickets, "now", lambda: held["t"].astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"))
    monkeypatch.setattr(net, "_now", lambda: held["t"])
    return at


@pytest.fixture
def tk(proj, run):
    code, out, _ = run("ticket", "new", "Home layout", "--json", "--by", "agent:x")
    assert code == 0
    return proj, json.loads(out)["id"]


def _add(run, tid, *extra, by="agent:x"):
    return run("ask", tid, f"Please look: {extra[1]}", *extra, "--json", "--by", by)


def _draft(run, tid, title="New block"):
    code, out, err = _add(run, tid, "--draft", title, "--then", "I build it.", "--ok", "Build it")
    assert code == 0, out + err
    return json.loads(out)


def _digest(root, tid, qid):
    q = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)
    return tickets.question_digest(q)


def test_review_is_in_help(run, capsys):
    with pytest.raises(SystemExit):
        run("--help")
    out = capsys.readouterr().out
    assert "review" in out and "the page where you answer what waits for you" in out


def test_no_subcommand_starts_the_page(run, monkeypatch):
    from orch import review_server

    seen = []
    monkeypatch.setattr(
        review_server, "serve", lambda args: seen.append((args.port, args.until, args.no_open)) or 0
    )
    assert run("review", "--port", "8500", "--until", "18:30", "--no-open")[0] == 0
    assert seen == [(8500, "18:30", True)]
    monkeypatch.setattr(review_server, "serve", lambda args: 2)
    with pytest.raises(SystemExit) as e:
        run("review")
    assert e.value.code == 2


def test_add_draft_shows_in_list_and_text(tk, run):
    root, tid = tk
    code, out, _ = run(
        "ask", tid, "New block", "--draft", "New block", "--then", "I build it.", "--by", "agent:x"
    )
    assert code == 0 and out.startswith("Asked q1, waiting.")
    q = tickets.load(root, tid)["questions"][0]
    assert q["card"]["kind"] == "draft" and q["shown"]["digest"] and q.get("kind") in (None, "plain")
    code, out, _ = run("review", "list", "--json")
    data = json.loads(out)
    assert data["workspace"] == root.name
    (c,) = [c for c in data["cards"] if c["ticket"] == tid]
    assert c["key"] == "q1" and c["kind"] == "draft" and c["digest"] == _digest(root, tid, "q1")
    code, out, _ = run("review", "list")
    assert "1 thing waits on you." in out and "New block" in out


def test_add_choose_with_files_and_suggest(tk, run):
    root, tid = tk
    (root / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nA")
    (root / "b.png").write_bytes(b"\x89PNG\r\n\x1a\nB")
    code, out, err = _add(
        run, tid, "--choose", "Which layout?", "--option", "A=As today:a.png", "--option",
        "B=Recent first:b.png", "--option", "C=Questions: first", "--suggest", "B", "--then", "I build it.",
    )  # fmt: skip
    assert code == 0, out + err
    q = json.loads(out)
    assert q["options"] == ["A", "B", "C"] and q["recommended"] == "B"
    opts = q["card"]["preview"]["options"]
    assert opts[0]["preview"]["src"].startswith("reviewed/") and opts[2]["title"] == "Questions: first"
    assert "preview" not in opts[2]


def test_drafts_card_three_pages_side_by_side(tk, run):
    """ORCH-257: the card a Fable ticket ends with (runs.drafts_text): three HTML drafts from the ticket's
    files folder, each a page tile on one choose card, one suggested."""
    root, tid = tk
    folder = root / ".orch" / "tickets" / tid / "artifacts"
    folder.mkdir(parents=True, exist_ok=True)
    for x in "abc":
        (folder / f"draft-{x}.html").write_text(f"<!doctype html><a href='#s2'>Next</a><p id='s2'>{x}</p>")
    code, out, err = _add(
        run, tid, "--choose", "Focus mode", "--option", "A=One column:artifacts/draft-a.html",
        "--option", "B=Two panes:artifacts/draft-b.html", "--option", "C=Chat first:artifacts/draft-c.html",
        "--describe", "A=Everything in one list", "--suggest", "B", "--then", "I build the one you pick.",
    )  # fmt: skip
    assert code == 0, out + err
    q = json.loads(out)
    assert q["options"] == ["A", "B", "C"] and q["recommended"] == "B"
    opts = q["card"]["preview"]["options"]
    assert [o["preview"]["type"] for o in opts] == ["page", "page", "page"]
    assert all(o["preview"]["src"].startswith("reviewed/") for o in opts)


def test_add_before_after_file_link_and_plan(tk, run):
    root, tid = tk
    (root / "o.png").write_bytes(b"\x89PNG\r\n\x1a\n1")
    (root / "n.png").write_bytes(b"\x89PNG\r\n\x1a\n2")
    (root / "p.md").write_text("First para.\n\nSecond para.\n")
    code, out, err = _add(
        run, tid, "--draft", "Block", "--before", "o.png", "--after", "n.png", "--then", "x"
    )
    assert code == 0 and json.loads(out)["card"]["preview"]["type"] == "compare", out + err
    code, out, err = _add(run, tid, "--plan", "Plan", "--file", "p.md", "--then", "x")
    assert code == 0 and json.loads(out)["card"]["preview"]["paras"] == ["First para.", "Second para."]
    code, out, err = _add(run, tid, "--link", "Site", "--open", "https://example.com/x", "--then", "x")
    assert code == 0, out + err
    assert "signs" not in json.loads(out)["card"]


def _md_card(root, run, tid, name, text):
    (root / name).write_text(text)
    code, out, err = _add(run, tid, "--plan", f"Plan {name}", "--file", name, "--then", "x")
    assert code == 0, out + err
    return json.loads(out)["card"]["preview"]["paras"]


def _md_blocks(paras):
    """The card's text as the dashboard shows it (widgets.js docBox joins the parts with an empty line,
    fileviewer.js renderMd: a line that starts with ``` opens or closes a code block): (is code, lines)."""
    blocks, code = [], False
    for line in "\n\n".join(paras).split("\n"):
        if line.startswith("```"):
            code = not code
            blocks.append((code, []))
        elif blocks:
            blocks[-1][1].append(line)
    return [b for b in blocks if b[1]], code


def test_md_file_card_keeps_code_indentation_after_an_empty_line(tk, run):
    """ORCH-5493: the card keeps a .md file as its empty-line parts and shows them joined again as Markdown.
    Each part was stripped, so the line after an empty line in a code block lost its spaces: wrong Python."""
    root, tid = tk
    text = "# Notes\n\n  \n```python\ndef a():\n    x = 1\n\n    return x\n```\n\n\nDone.  \n"
    paras = _md_card(root, run, tid, "notes.md", text)
    assert paras == ["# Notes", "```python\ndef a():\n    x = 1", "    return x\n```", "Done."]
    code_lines = ["def a():", "    x = 1", "", "    return x"]
    assert _md_blocks(paras) == ([(True, code_lines), (False, ["", "Done."])], False)
    # a .txt file is shown as plain paragraphs: its parts stay stripped
    (root / "notes.txt").write_text("One.\n\n    two\n")
    code, out, err = _add(run, tid, "--plan", "Text", "--file", "notes.txt", "--then", "x")
    assert code == 0 and json.loads(out)["card"]["preview"]["paras"] == ["One.", "two"], out + err


def test_md_file_card_closes_a_code_block_cut_at_the_limit(tk, run):
    """ORCH-5493: a part of over 2000 characters is cut; cut inside a code block it lost the closing line and
    everything after it on the card showed as code. The cut part is closed, a block that goes on in the
    next part is opened again, and no part is over the limit a card allows."""
    root, tid = tk
    long = "\n".join(f"    line {i:04}" for i in range(300))  # one part of about 4000 characters
    paras = _md_card(root, run, tid, "cut.md", f"Intro.\n\n```\n{long}\n```\n\nAfter the code.\n")
    assert all(len(p) <= 2000 for p in paras)
    assert paras[0] == "Intro." and paras[1].endswith("\n```") and paras[2:] == ["After the code."]
    blocks, open_at_end = _md_blocks(paras)
    assert not open_at_end and blocks[0][0] and blocks[0][1][0] == "    line 0000"
    assert blocks[1:] == [(False, ["", "After the code."])]
    # the block goes on after the cut part: its next part is code again, and what follows it is not
    text = f"```\n{long}\n\n    tail = 1\n```\n\nAfter.\n\n```\n{long}\n\n```\n\nEnd.\n"
    paras = _md_card(root, run, tid, "on.md", text)
    assert all(len(p) <= 2000 for p in paras)
    assert paras[1:3] == ["```\n    tail = 1\n```", "After."] and paras[4:] == ["End."]
    blocks, open_at_end = _md_blocks(paras)
    assert [c for c, _ in blocks] == [True, False, True, False, True, False] and not open_at_end
    assert blocks[2][1] == ["    tail = 1"] and blocks[3][1] == ["", "After.", ""]
    assert blocks[5][1] == ["", "End."]


def test_text_card_reads_the_tickets_own_artifact(tk, run):
    """#2326, #1062: --file artifacts/plan.md was always refused; it reads the ticket's own file, as images
    and pages do. A missing or too large one is still refused."""
    root, tid = tk
    folder = root / ".orch" / "tickets" / tid / "artifacts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "plan.md").write_text("Goal.\n\nSteps.\n")
    (folder / "glance.json").write_text(json.dumps({"headline": "All green"}))
    (folder / "big.md").write_text("x" * (65 * 1024))
    code, out, err = _add(run, tid, "--plan", "Plan", "--file", "artifacts/plan.md", "--then", "x")
    assert code == 0, out + err
    assert json.loads(out)["card"]["preview"]["paras"] == ["Goal.", "Steps."]
    code, out, err = _add(run, tid, "--plan", "Glance", "--file", "artifacts/glance.json", "--then", "x")
    assert code == 0 and json.loads(out)["card"]["preview"]["headline"] == "All green", out + err
    for name in ("artifacts/nope.md", "artifacts/big.md", "artifacts/../../../x.md"):
        code, out, _ = _add(run, tid, "--plan", "Plan", "--file", name, "--then", "x")
        assert code == 2 and json.loads(out)["code"] == "refused", name


def test_card_reads_the_path_artifacts_dir_prints(tk, run):
    """ORCH-1777: .orch/tickets/<this ticket>/artifacts/<name> (what `orch ticket artifacts-dir` prints, also
    with backslashes) is read as artifacts/<name> for text, glance and option cards."""
    root, tid = tk
    folder = root / ".orch" / "tickets" / tid / "artifacts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "intro.md").write_text("New intro.\n\nSecond part.\n")
    (folder / "note.txt").write_text("Plain note.\n")
    (folder / "card.json").write_text(json.dumps({"headline": "Ready."}))
    (folder / "a.md").write_text("Option A.\n")
    for src in (f".orch/tickets/{tid}/artifacts/intro.md", f".orch\\tickets\\{tid}\\artifacts\\intro.md"):
        code, out, err = _add(run, tid, "--draft", "Intro", "--file", src, "--then", "x")
        assert code == 0, out + err
        pv = json.loads(out)["card"]["preview"]
        assert pv["heading"] == "intro.md" and pv["paras"] == ["New intro.", "Second part."]
    code, out, err = _add(
        run, tid, "--draft", "Note", "--file", f".orch/tickets/{tid}/artifacts/note.txt", "--then", "x"
    )
    assert code == 0 and json.loads(out)["card"]["preview"]["paras"] == ["Plain note."], out + err
    code, out, err = _add(
        run, tid, "--draft", "Glance", "--file", f".orch/tickets/{tid}/artifacts/card.json", "--then", "x"
    )
    assert code == 0 and json.loads(out)["card"]["preview"]["headline"] == "Ready.", out + err
    code, out, err = _add(
        run, tid, "--choose", "Pick", "--option", "A=Title:artifacts/a.md", "--option", "B=Two", "--then", "x"
    )
    assert code == 0, out + err
    assert json.loads(out)["card"]["preview"]["options"][0]["preview"]["paras"] == ["Option A."]


def test_card_reads_every_spelling_of_the_tickets_own_file(tk, run):
    """ORCH-2364 (report r-1127-0932-t_wbj2b5): the path `orch ticket artifacts` prints, the full path on
    this computer and the bare name all mean artifacts/<name>, for a text and for a picture."""
    root, tid = tk
    folder = root / ".orch" / "tickets" / tid / "artifacts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "x.md").write_text("Draft text.\n")
    (folder / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n1")
    (root / "docs").mkdir()
    (root / "docs" / "y.md").write_text("In the workspace.\n")
    printed = run("ticket", "artifacts", tid)[1]
    assert f".orch/tickets/{tid}/artifacts/x.md" in printed
    texts = (f".orch/tickets/{tid}/artifacts/x.md", str(folder / "x.md"), "x.md", "artifacts/x.md")
    for n, src in enumerate(texts):  # a new title each time: the same question twice is one question
        code, out, err = _add(run, tid, "--draft", f"Intro {n}", "--file", src, "--then", "x")
        assert code == 0, src + out + err
        q = json.loads(out)
        assert q["id"] == f"q{n + 1}" and q["card"]["preview"]["paras"] == ["Draft text."], src
    shots = (f".orch/tickets/{tid}/artifacts/shot.png", str(folder / "shot.png"), "shot.png")
    for n, src in enumerate(shots):
        code, out, err = _add(run, tid, "--draft", f"Shot {n}", "--file", src, "--then", "x")
        assert code == 0, src + out + err
        q = json.loads(out)
        assert q["id"] == f"q{len(texts) + n + 1}" and q["card"]["preview"]["type"] == "img", src
    code, out, err = _add(run, tid, "--draft", "Doc", "--file", str(root / "docs" / "y.md"), "--then", "x")
    assert code == 0 and json.loads(out)["card"]["preview"]["paras"] == ["In the workspace."], out + err
    # a file of the same name in the workspace folder is the one a bare name means, as before
    (root / "x.md").write_text("Workspace file.\n")
    code, out, err = _add(run, tid, "--draft", "Again", "--file", "x.md", "--then", "x")
    assert code == 0 and json.loads(out)["card"]["preview"]["paras"] == ["Workspace file."], out + err


def test_card_file_refusals_name_the_form_that_works(tk, run, tmp_path_factory):
    """ORCH-2364: a path outside the workspace, another ticket's file and a missing picture are refused with
    artifacts/<name> in the sentence."""
    root, tid = tk
    outside = tmp_path_factory.mktemp("outside") / "x.md"
    outside.write_text("Not ours.\n")
    other = root / ".orch" / "tickets" / "t_other1" / "artifacts"
    for src in (str(outside), str(other / "x.md"), "nope.png", str(root / ".orch" / "secrets" / "k.md")):
        code, out, _ = _add(run, tid, "--draft", "T", "--file", src, "--then", "x")
        assert code == 2 and "artifacts/<name>" in json.loads(out)["error"], src + out
    assert tickets.load(root, tid)["questions"] == []


def test_option_picture_by_full_path(tk, run, tmp_path_factory):
    """ORCH-3399: --option "ID=Title:/full/path.png" takes a picture of the ticket's files by its full path,
    and one outside the workspace is refused in plain words with the whole path and the form that works
    (it was "'/Users/.../a.pn' is not a plain file path": a cut name that looked like a parsing bug)."""
    root, tid = tk
    folder = root / ".orch" / "tickets" / tid / "artifacts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "a.png").write_bytes(b"\x89PNG\r\n\x1a\nA")
    code, out, err = _add(
        run, tid, "--choose", "Which one?", "--option", f"A=First look:{folder / 'a.png'}",
        "--option", "B=Leave it", "--then", "I build it.",
    )  # fmt: skip
    assert code == 0, out + err
    opts = json.loads(out)["card"]["preview"]["options"]
    assert opts[0]["title"] == "First look" and opts[0]["preview"]["type"] == "img"
    outside = tmp_path_factory.mktemp("share-3399-long-folder-name") / "pick-a.png"
    outside.write_bytes(b"\x89PNG\r\n\x1a\nA")
    code, out, _ = _add(
        run, tid, "--choose", "Which other?", "--option", f"A=First look:{outside}",
        "--option", "B=Leave it", "--then", "I build it.",
    )  # fmt: skip
    error = json.loads(out)["error"]
    assert code == 2 and "is outside this workspace" in error and str(outside) in error, out
    assert "artifacts/<name>" in error and "not a plain file path" not in error
    assert len(tickets.load(root, tid)["questions"]) == 1


def test_option_splits_title_from_a_windows_full_path(tk):
    """ORCH-3399: in "A=Title:C:\\x\\a.png" the colon after the drive letter is part of the path, not the
    title's end (Windows CI got the title "First look:C")."""
    from orch import cli_review

    root, tid = tk
    with pytest.raises(review.Refused) as e:
        cli_review._option(root, "A=First look:C:\\shots\\a.png", tid)
    assert "'C:\\shots\\a.png' is outside this workspace" in str(e.value)
    assert cli_review._option(root, "B=Time: 9:30", tid) == {"id": "B", "title": "Time: 9:30"}


def test_option_picture_with_a_space_in_its_path(tk):
    """ORCH-3399: a space in the path (a workspace in "OneDrive - Firma") made the whole text the title: no
    picture and no error. A title that only ends in a file name stays a title."""
    from orch import cli_review

    root, tid = tk
    folder = root / "My Files"
    folder.mkdir()
    own = tickets.artifacts_path(root, tid)
    own.mkdir(parents=True, exist_ok=True)
    for f in (folder / "a b.png", own / "c d.png"):
        f.write_bytes(b"\x89PNG\r\n\x1a\nA")
    for path in ("My Files/a b.png", str(folder / "a b.png"), "artifacts/c d.png", str(own / "c d.png")):
        got = cli_review._option(root, f"A=First look:{path}", tid)
        assert got["title"] == "First look" and got["preview"]["type"] == "img", path
    with pytest.raises(review.Refused, match="is outside this workspace"):
        cli_review._option(root, "A=First look:C:\\My shots\\a.png", tid)
    title = "Keep both: the old one and new.png"
    assert cli_review._option(root, f"B={title}", tid) == {"id": "B", "title": title}


@pytest.mark.parametrize(
    "src, says",
    [
        (".orch/tickets/t_other1/artifacts/x.md", "inside a .orch folder"),  # another ticket stays refused
        (".orch/secrets/key.md", "inside a .orch folder"),
        ("artifacts/nope.md", "was not found (checked .orch/tickets/"),
        ("docs/nope.md", "was not found (checked docs/nope.md)"),
        ("artifacts/big.md", "over the 64 KB limit"),
        ("big.md", "over the 64 KB limit"),
    ],
)
def test_text_card_refusals_name_the_cause(tk, run, src, says):
    """ORCH-1777: one message per cause instead of 'was not found or is too large'."""
    root, tid = tk
    folder = root / ".orch" / "tickets" / tid / "artifacts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "big.md").write_text("x" * (65 * 1024))
    (root / "big.md").write_text("x" * (65 * 1024))
    code, out, _ = _add(run, tid, "--draft", "T", "--file", src, "--then", "x")
    assert code == 2 and json.loads(out)["code"] == "refused"
    error = json.loads(out)["error"]
    assert says in error and "or is too large" not in error, error
    assert tickets.load(root, tid)["questions"] == []


@pytest.mark.parametrize(
    "extra",
    [
        ["--choose", "T", "--option", "A=One", "--then", "x"],  # one option only
        ["--choose", "T", "--option", "A=One", "--option", "B=Two", "--suggest", "Z", "--then", "x"],
        ["--draft", "T", "--before", "a.png", "--then", "x"],  # before without after
        ["--draft", "T", "--option", "A=One", "--then", "x"],  # option without choose
        ["--link", "T", "--then", "x"],  # a link needs an address
        ["--draft", "T", "--file", "nope.png", "--then", "x"],  # missing file
        ["--draft", "T", "--file", "https://x.test/a.png", "--then", "x"],  # a link as a file
        ["--draft", "T", "--open", "javascript:alert(1)", "--then", "x"],
    ],
)
def test_add_refusals(tk, run, extra):
    root, tid = tk
    code, out, err = _add(run, tid, *extra)
    assert code == 2 and json.loads(out)["code"] == "refused"
    assert tickets.load(root, tid)["questions"] == []


def test_add_needs_then_and_a_ticket(tk, run):
    root, tid = tk
    code, out, _ = _add(run, tid, "--draft", "T")  # --then is needed with a card
    assert code == 2 and "--then" in out
    code, out, _ = _add(run, "t_nonexistent", "--draft", "T", "--then", "x")
    assert code == 2


def test_answer_ok_resumes_helper_and_records(tk, run, monkeypatch, person_grant):
    root, tid = tk
    q = _draft(run, tid)
    seen = []
    monkeypatch.setattr("orch.runs_live.pass_answer", lambda *a, **k: seen.append((a, k)))
    person_grant(root)  # a signed-in page (ORCH-582: only a person picks a draft)
    code, out, err = run(
        "review", "answer", tid, q["id"], "--verdict", "ok", "--digest", _digest(root, tid, q["id"]),
        "--via", "page", "--by", ME, "--json",
    )  # fmt: skip
    assert code == 0, out + err
    e = json.loads(out)
    assert e["decision"]["action"] == "approve" and e["answered_by"] == ME and e["via"] == "page"
    assert len(seen) == 1 and seen[0][1] == {"wait": False}
    code, out, _ = run("review", "list", "--json")
    assert json.loads(out)["cards"] == []


def _two_questions(run, tid):
    for text in ("First?", "Second?"):
        code, out, err = run(
            "ask", tid, text, "--option", "A", "--option", "B", "--recommend", "A", "--by", "agent:x"
        )
        assert code == 0, out + err


def test_the_last_answer_returns_at_once_and_starts_the_asker_detached(tk, run, monkeypatch):
    """ORCH bug 25 Nov: answering the last open question started the asking helper inside the answer command;
    filling the ticket's copy (git took over 60 s on a full disk) kept `orch review answer` from returning for
    minutes. The start now runs in a detached `orch run _resume`; the answer returns with its Next line."""
    from orch import runs, runs_live

    root, tid = tk
    _two_questions(run, tid)
    monkeypatch.setattr(runs_live, "resume_soon", _REAL_RESUME_SOON)
    monkeypatch.setattr(runs_live, "resume_after_answer", _REAL_RESUME)

    def hangs(*a, **k):  # a start that cannot run: in the answer command it would block it
        raise AssertionError("the helper start ran inside the answer command")

    monkeypatch.setattr(runs, "start", hangs)
    spawned = []
    monkeypatch.setattr(runs_live.subprocess, "Popen", lambda argv, **kw: spawned.append((argv, kw)))
    code, out, err = run("review", "answer", tid, "q2", "--verdict", "ok", "--picked", "A", "--by", ME)
    assert code == 0, out + err
    assert spawned == []  # q1 is still open: nothing to start
    code, out, err = run("review", "answer", tid, "q1", "--verdict", "ok", "--picked", "B", "--by", ME)
    assert code == 0, out + err
    assert "Answered q1: B" in out and "\nNext: " in out
    ((argv, kw),) = spawned
    assert argv[-6:] == ["run", "_resume", tid, "q1", "--by", ME]
    assert kw["env"]["ORCH_ROOT"] == str(root) and kw["stdin"] is not None
    assert (root / ".orch" / "run" / "logs" / f"{tid}-resume.log").exists()


def test_run_resume_starts_the_asker_and_says_why_not(tk, run, monkeypatch):
    """The detached `orch run _resume` is resume_after_answer: a refused start says so on the ticket."""
    from orch import runs, runs_live
    from orch.errors import Refused

    root, tid = tk
    _two_questions(run, tid)
    monkeypatch.setattr(runs_live, "resume_after_answer", _REAL_RESUME)
    code, out, _ = run("run", "_resume", tid, "q1", "--by", ME)
    assert code != 0  # not answered yet: nothing is started
    started = []

    def full(root_, tid_, by, **kw):
        started.append((tid_, by))
        raise Refused("every helper place is taken")

    monkeypatch.setattr(runs, "start", full)
    for qid, pick in (("q1", "A"), ("q2", "B")):
        run("review", "answer", tid, qid, "--verdict", "ok", "--picked", pick, "--by", ME)
    started.clear()  # the conftest runs the detached start in-process; here it is called on its own
    code, out, err = run("run", "_resume", tid, "q2", "--by", ME)
    assert code == 0, out + err
    assert started == [(tid, ME)]
    lines = [h["text"] for h in tickets.load(root, tid)["history"]]
    assert "The helper could not start: every helper place is taken" in lines


def test_answer_talk_with_note_and_answered_list(tk, run, person_grant):
    root, tid = tk
    q = _draft(run, tid)
    note = json.dumps({"changes": ["Shorter title."], "pins": [{"n": 1, "on": "title", "text": "here"}]})
    person_grant(root)
    code, out, err = run(
        "review", "answer", tid, q["id"], "--verdict", "talk", "--note", note, "--by", ME, "--json"
    )
    assert code == 0, out + err
    code, out, _ = run("review", "list", "--answered", "--json")
    (e,) = json.loads(out)
    assert e["ticket"] == tid and e["by"] == ME and e["via"] == "cli" and e["at"]
    d = e["decision"]
    assert d["action"] == "send_back" and d["changes"] == ["Shorter title."] and d["pins"][0]["n"] == 1
    assert {"card", "shown", "id"} <= set(e)
    # every Answered card can name its ticket and what was asked (ORCH-172: no bare "Answered" cards)
    assert e["ticket_title"] == "Home layout" and e["ticket_key"] and e["text"] == "Please look: New block"
    code, out, _ = run("review", "list", "--answered")
    assert "Answered (newest first)" in out and "Send back" in out


def test_a_long_send_back_note_reaches_the_helper_whole(tk, run, person_grant, monkeypatch):
    """#1174, #1775: a send-back comment was saved cut off after about 80 characters ("…"); the answer and
    the run input (runs_live.pass_answer sends the answer) are what the helper reads: the whole comment."""
    from orch import runs_live

    root, tid = tk
    q = _draft(run, tid)
    passed = []
    monkeypatch.setattr(runs_live, "pass_answer", lambda root, tid, entry, who, **k: passed.append(entry))
    words = "Make the draft more detailed: " + " ".join(f"point{i} needs a line of its own" for i in range(9))
    assert 280 < len(words) <= 500
    person_grant(root)
    code, out, err = run(
        "review", "answer", tid, q["id"], "--verdict", "talk", "--note", json.dumps({"text": words}),
        "--by", ME, "--via", "dashboard", "--json",
    )  # fmt: skip
    assert code == 0, out + err
    saved = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == q["id"])
    assert saved["answer"] == f"Send back for changes: {words}." and "…" not in saved["answer"]
    assert [e["answer"] for e in passed] == [saved["answer"]]


def test_answer_choose_picked_and_change_again(tk, run):
    root, tid = tk
    code, out, _ = _add(
        run, tid, "--choose", "Which?", "--option", "A=One", "--option", "B=Two", "--then", "x"
    )
    qid = json.loads(out)["id"]
    code, out, err = run("review", "answer", tid, qid, "--verdict", "ok", "--by", ME, "--json")
    assert code == 2 and json.loads(out)["code"] == "refused"  # pick one
    run("review", "answer", tid, qid, "--verdict", "ok", "--picked", "A", "--by", ME)
    code, out, err = run(
        "review", "answer", tid, qid, "--verdict", "ok", "--picked", "B", "--by", ME, "--json"
    )
    assert code == 0, out + err
    assert json.loads(out)["decision"]["replaces"] == qid


def test_answer_choose_in_own_words_is_the_answer_not_a_send_back(tk, run):
    """ORCH-246: words on a question with options are the person's answer, as on Home's "Write your own"."""
    root, tid = tk
    code, out, _ = _add(
        run, tid, "--choose", "Which?", "--option", "A=One", "--option", "B=Two", "--then", "x"
    )
    qid = json.loads(out)["id"]
    note = json.dumps({"changes": ["Neither: use a drop-down."]})
    code, out, err = run(
        "review", "answer", tid, qid, "--verdict", "talk", "--note", note, "--by", ME, "--json"
    )
    assert code == 0, out + err
    assert json.loads(out)["decision"]["summary"] == "Neither: use a drop-down."
    q = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)
    assert "Send back" not in str(q["answer"]) and "drop-down" in str(q["answer"])


def _own_words(run, person_grant, root, tid, path, text):
    """Ask a plain question and answer it in own words the way `path` does; the question's id."""
    code, out, err = run("ask", tid, "Which size?", "--option", "Small", "--option", "Large",
                         "--recommend", "Small", "--json", "--by", "agent:x")  # fmt: skip
    assert code == 0, out + err
    qid = json.loads(out)["id"]
    person_grant(root)
    if path == "review":  # Review > Comment > Send my answer (the dashboard's review.answer)
        note = json.dumps({"words": {"text": text}, "pins": []})
        args = ("review", "answer", tid, qid, "--verdict", "talk", "--note", note)
    elif path == "review page":  # the same from the page `orch review` serves: {text, pins}
        note = json.dumps({"text": text, "pins": []})
        args = ("review", "answer", tid, qid, "--verdict", "talk", "--note", note)
    else:  # orch answer, and the ticket page's "Write your own"
        args = ("answer", tid, qid, text)
    via = () if path == "cli" else ("--via", "dashboard")
    code, out, err = run(*args, "--by", ME, *via)
    assert code == 0, out + err
    return qid


LONG_WORDS = ("Neither of them, please. " + "Take the round one with a line of its own; " * 40)[:1499] + "."


@pytest.mark.parametrize("path", ["review", "review page", "ticket page", "cli"])
def test_own_words_reach_the_helper_whole_on_every_path(tk, run, person_grant, monkeypatch, path):
    """ORCH-5102: Review kept 400 characters of an answer the ticket page and `orch answer` keep whole."""
    from orch import runs

    root, tid = tk
    assert len(LONG_WORDS) == 1500
    monkeypatch.setattr(runs, "state", lambda rec: "alive")
    monkeypatch.setattr(runs, "read", lambda root, tid: {"run": "r_1"})
    sent = []
    monkeypatch.setattr(runs_live, "send", lambda root, tid, by, text, *a, **k: sent.append(text))
    qid = _own_words(run, person_grant, root, tid, path, LONG_WORDS)
    q = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)
    assert q["answer"] == LONG_WORDS
    assert sent == [f"Answer to your question {qid} (Which size?): {LONG_WORDS}"]


def test_ticket_show_has_both_own_words_answers_whole_and_no_send_back(tk, run, person_grant):
    root, tid = tk
    first, second = "First: " + LONG_WORDS[7:], "Second: " + LONG_WORDS[8:]
    _own_words(run, person_grant, root, tid, "review", first)
    qid = _own_words(run, person_grant, root, tid, "review", second)
    code, out, _ = run("ticket", "show", tid)
    assert code == 0 and first in out and second in out
    assert f"Answered in their own words ({qid}: Which size?)." in out
    assert "Sent back" not in out and "Not allowed by this answer" not in out


def test_own_words_on_a_question_without_options_are_the_answer(tk, run):
    root, tid = tk
    tickets.ask(root, tid, "What is the shop called?", [], None, "agent:x")  # `orch ask` wants options
    qid = tickets.load(root, tid)["questions"][0]["id"]
    review.decide(root, tid, qid, "talk", None, {"words": {"text": "Snow & Sun"}}, by=ME, via="dashboard")
    q = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == qid)
    assert q["answer"] == "Snow & Sun"
    assert "Sent back" not in run("ticket", "show", tid)[1]


def test_answer_digest_changed(tk, run):
    root, tid = tk
    q = _draft(run, tid)
    for d in ("0" * 64, "nonsense"):
        code, out, _ = run(
            "review", "answer", tid, q["id"], "--verdict", "ok", "--digest", d, "--by", ME, "--json"
        )
        assert code == 2 and json.loads(out)["code"] == "changed"
    assert tickets.load(root, tid)["questions"][0]["answer"] is None


def test_answer_agent_acting_as_person_needs_person(tk, run, monkeypatch):
    root, tid = tk
    q = _draft(run, tid)
    monkeypatch.setenv("CLAUDECODE", "1")
    code, out, _ = run("review", "answer", tid, q["id"], "--verdict", "ok", "--by", ME, "--json")
    assert code == 2 and json.loads(out)["code"] == "needs_person"
    code, out, _ = run("review", "answer", tid, q["id"], "--verdict", "ok", "--by", "agent:x", "--json")
    assert code == 2 and json.loads(out)["code"] == "needs_person"
    assert tickets.load(root, tid)["questions"][0]["answer"] is None


def test_unattended_review_leaves_the_decision_for_the_terminal(tk, run, monkeypatch):
    root, tid = tk
    monkeypatch.setattr(tickets, "attended", lambda: False)
    _in_review(root, tid)
    code, out, _ = run("review", "answer", tid, "review", "--verdict", "ok", "--json")
    assert code == 2 and json.loads(out)["code"] == "needs_person"
    code, _, err = run("review", "undo", tid)
    assert code == 2 and "Only a person" in err
    assert tickets.load(root, tid)["status"] == "review"
    monkeypatch.setattr(tickets, "attended", lambda: True)
    monkeypatch.setenv("ORCH_RUN", "r_test")
    code, out, _ = run("review", "answer", tid, "review", "--verdict", "ok", "--json")
    assert code == 2 and json.loads(out)["code"] == "needs_person"
    monkeypatch.delenv("ORCH_RUN")
    code, out, err = run("review", "answer", tid, "review", "--verdict", "ok")
    assert code == 0, out + err
    assert tickets.load(root, tid)["status"] == "done"


def test_answer_too_large_note_and_unknown_keys(tk, run):
    root, tid = tk
    q = _draft(run, tid)
    big = json.dumps({"words": {"text": "x" * (review.MAX_NOTE_BYTES + 10)}})
    code, out, _ = run(
        "review", "answer", tid, q["id"], "--verdict", "talk", "--note", big, "--by", ME, "--json"
    )
    assert code == 2 and json.loads(out)["code"] == "too_large"
    code, out, _ = run("review", "answer", tid, "q9", "--verdict", "ok", "--by", ME, "--json")
    assert code == 2 and json.loads(out)["code"] == "not_found"
    code, out, _ = run("review", "answer", tid, "bogus", "--verdict", "ok", "--by", ME, "--json")
    assert code == 2 and json.loads(out)["code"] == "not_found"
    code, out, _ = run("review", "answer", tid, q["id"], "--verdict", "talk", "--by", ME, "--json")
    assert code == 2 and json.loads(out)["code"] == "refused"  # words alone need something to change


def _in_review(root, tid, *, finished=True):
    tickets.check_add(root, tid, "Write it", "agent:claude")
    if finished:
        tickets.check_done(root, tid, "c1", ['{"type":"note","ref":"wrote it"}'], "agent:claude")
    tickets.set_status(root, tid, "review", "agent:claude")


def test_answer_check_card_ok_and_changes(tk, run):
    root, tid = tk
    _in_review(root, tid)
    code, out, _ = run("review", "list", "--json")
    (c,) = [c for c in json.loads(out)["cards"] if c["key"] == "review"]
    code, out, err = run(
        "review", "answer", tid, "review", "--verdict", "ok", "--digest", "f" * 64, "--by", ME, "--json"
    )
    assert code == 2 and json.loads(out)["code"] == "changed"
    code, out, err = run(
        "review", "answer", tid, "review", "--verdict", "ok", "--digest", c["digest"], "--by", ME, "--json"
    )
    assert code == 0, out + err
    assert tickets.load(root, tid)["status"] == "done"


def test_answer_check_send_back_needs_note(tk, run):
    root, tid = tk
    _in_review(root, tid)
    code, out, _ = run("review", "answer", tid, "review", "--verdict", "no", "--by", ME, "--json")
    assert code == 2 and json.loads(out)["code"] == "refused"
    note = json.dumps({"changes": ["Redo the test."]})
    code, out, err = run(
        "review", "answer", tid, "review", "--verdict", "talk", "--note", note, "--by", ME, "--json"
    )
    assert code == 0, out + err
    assert tickets.load(root, tid)["status"] not in ("review", "done")


def _check_card(run):
    code, out, _ = run("review", "list", "--json")
    return next(c for c in json.loads(out)["cards"] if c["key"] == "review")


def _ok(run, tid, digest):
    code, out, err = run(
        "review", "answer", tid, "review", "--verdict", "ok", "--digest", digest, "--by", ME, "--json"
    )
    return code, json.loads(out) if out.strip() else {}, err


def test_a_second_looks_good_says_it_is_done_already(tk, run, clock):
    """ORCH-548: a Looks good saved twice (another tab, the phone, a page that sent its held answers again)
    is not a failure: it says the ticket is Done, who did it and when (code decided), never "not waiting for
    your review"."""
    root, tid = tk
    _in_review(root, tid)
    digest = _check_card(run)["digest"]
    assert _ok(run, tid, digest)[0] == 0
    code, out, _ = _ok(run, tid, digest)
    assert code == 2 and out["code"] == "decided", out
    assert out["error"].startswith("Already Done: you accepted it today "), out
    assert tickets.load(root, tid)["status"] == "done"


@pytest.mark.parametrize(
    ("accepted", "looked", "said"),
    [
        ("2026-11-21T23:59:40", "2026-11-21T23:59:40", "today 23:59"),
        ("2026-11-21T23:59:59", "2026-11-21T23:59:59", "today 23:59"),
        ("2026-11-22T00:00:05", "2026-11-22T00:00:05", "today 00:00"),
        # Midnight between the accept and the look: the same refusal, only the time word is honest about it.
        ("2026-11-21T23:59:40", "2026-11-22T00:00:05", "yesterday 23:59"),
    ],
)
def test_looks_good_after_the_reviewer_accepted_says_so(tk, run, clock, accepted, looked, said):
    root, tid = tk
    clock(accepted)
    _in_review(root, tid)
    digest = _check_card(run)["digest"]
    assert run("config", "set", "workflow.reviewer", "on")[0] == 0
    tickets.accept_for_owner(root, tid, "small change, every task has evidence")
    clock(looked)
    code, out, _ = _ok(run, tid, digest)
    assert code == 2 and out["code"] == "decided", out
    want = f"Already Done: the Reviewer accepted it for you {said}. Nothing more to press."
    assert out["error"] == want, out


def test_looks_good_after_the_reviewer_sent_it_back_says_why(tk, run, clock):
    """The race with the Reviewer (ORCH-548): it sent the ticket back in the seconds before the person's Looks
    good was saved. The answer names the Reviewer's reason and what happens next, even with the card's old
    digest."""
    root, tid = tk
    _in_review(root, tid)
    digest = _check_card(run)["digest"]
    tickets.ask_for_changes(root, tid, "Pull request #12 is not merged yet.", tickets.REVIEWER)
    code, out, _ = _ok(run, tid, digest)
    assert code == 2 and out["code"] == "decided", out
    assert out["error"].startswith("The Reviewer sent it back today "), out
    assert (
        ": Pull request #12 is not merged yet. It is To do now and comes back to Check"
        " when the helper is done." in out["error"]
    ), out
    assert tickets.load(root, tid)["status"] == "ready"


def test_looks_good_after_you_sent_it_back(tk, run, clock):
    root, tid = tk
    _in_review(root, tid)
    digest = _check_card(run)["digest"]
    note = json.dumps({"changes": ["Redo the test."]})
    assert run("review", "answer", tid, "review", "--verdict", "talk", "--note", note, "--by", ME)[0] == 0
    code, out, _ = _ok(run, tid, digest)
    assert code == 2 and out["code"] == "decided", out
    assert out["error"].startswith("You sent it back today "), out


def test_an_open_step_is_left_and_close_it_says_so(tk, run):
    """ORCH-2593 (owner picked draft C, 30 Nov; was ORCH-548): an open step no longer turns the close button
    off. The card says what is left, suggests Keep working with the step written in, and Done says it
    closes with the step not done."""
    root, tid = tk
    _in_review(root, tid, finished=False)
    card = _check_card(run)
    assert "blocked" not in card["card"]
    left = card["card"]["left"]
    assert left["tone"] == "warn" and left["title"] == "1 step is left" and left["fill"] == left["text"]
    assert card["card"]["suggest"] == "no"
    assert card["card"]["then"].startswith("Closes with 1 step not done. Nothing else starts.")
    wire = review.wire_card(card["card"], {})
    assert (
        wire["then"].startswith("1 step is left: ")
        and "Done: Closes with 1 step not done." in wire["then"]
    )
    assert wire["then"].endswith("Keep working: A helper starts on it in this ticket.")
    assert _ok(run, tid, card["digest"])[0] == 0
    assert tickets.load(root, tid)["status"] == "done"


def test_an_open_question_turns_looks_good_off(tk, run):
    root, tid = tk
    _in_review(root, tid)
    # a plain question keeps a ticket out of Check (set_status refuses); an add-on's own question does not
    tickets.ask(root, tid, "Start the run?", ["Start", "Not now"], None, "agent:x", kind="factory:start")
    tickets.set_status(root, tid, "review", "agent:claude")
    card = _check_card(run)
    assert card["card"]["blocked"] == (
        "A question on this ticket still waits for your answer. Answer it first, then press Done."
    )
    # ORCH-2521: the Review row's line says what is missing, never the page's own "Done is off"
    assert card["card"]["need"] == "A question on this ticket still waits for your answer"
    assert _ok(run, tid, card["digest"])[0] == 2
    assert run("review", "answer", tid, "q1", "--verdict", "ok", "--picked", "Start", "--by", ME)[0] == 0
    card = _check_card(run)
    assert "blocked" not in card["card"]
    assert _ok(run, tid, card["digest"])[0] == 0
    assert tickets.load(root, tid)["status"] == "done"


def test_an_unmerged_pull_request_and_a_second_look_only_say_so(tk, run):
    """Owner 18 Nov (ORCH-548): a pull request not merged yet and the Reviewer's second look still to come do
    not
    stop Looks good; the card's "If you approve" line says them, and Looks good makes the ticket Done."""
    from orch import lookreview

    root, tid = tk
    _in_review(root, tid)
    tickets.ref_add(root, tid, "https://github.com/acme/app/pull/12", "agent:x")
    t = tickets.load(root, tid)
    for r in t["refs"]:  # as the pull-requests add-on keeps them
        r.update(kind="github-pr", status="ready to merge")
    assert review.check_card(t, root)["then"] == (
        "The ticket is done, although pull request #12 is not merged yet. Nothing else starts. "
        "Nobody looks after the merge then."
    )
    lookreview.queue(root, tid, "the look of a page changed")
    t = tickets.load(root, tid)
    for r in t["refs"]:
        r.update(kind="github-pr", status="merged")
    assert review.check_card(t, root)["then"] == (
        review.CHECK_DONE + " The Reviewer's second look is not needed then."
    )
    assert "blocked" not in review.check_card(t, root)
    assert _ok(run, tid, _check_card(run)["digest"])[0] == 0
    assert tickets.load(root, tid)["status"] == "done"


def test_ticket_show_lists_what_applies_now_and_the_answers(tk, run, person_grant):
    root, tid = tk
    q = _draft(run, tid)
    code, out, _ = run("ticket", "show", tid)
    assert "Needs an answer" in out and "What applies now" not in out
    person_grant(root)
    run("review", "answer", tid, q["id"], "--verdict", "ok", "--by", ME)
    code, out, _ = run("ticket", "show", tid)
    assert "What applies now" in out and "Build it" in out and "Answered q1:" in out
    assert "Decisions" not in out and "History (newest first)" not in out


def test_ticket_show_plain_answer_is_listed(tk, run):
    root, tid = tk
    run("ask", tid, "Ship it?", "--option", "Yes", "--option", "No", "--recommend", "Yes", "--by", "agent:x")
    run("answer", tid, "q1", "Yes", "--by", ME)
    code, out, _ = run("ticket", "show", tid)
    assert "Answered q1: Ship it? - Yes" in out and "What applies now" not in out


def test_wait_returns_the_answer_and_times_out(tk, run, monkeypatch, person_grant):
    root, tid = tk
    q = _draft(run, tid)
    monkeypatch.setattr("orch.cli_review.time.sleep", lambda s: None)
    code, out, err = run("review", "wait", tid, "--timeout", "0", "--json")
    assert code == 2 and json.loads(out)["code"] == "busy"
    person_grant(root)
    run("review", "answer", tid, q["id"], "--verdict", "ok", "--via", "phone", "--by", ME)
    code, out, _ = run("review", "wait", tid)
    assert code == 0 and "(pat, phone," in out
    code, out, _ = run("review", "wait", tid, "q7", "--json")
    assert code == 2 and json.loads(out)["code"] == "not_found"


def test_wait_polls_until_answered(tk, run, monkeypatch):
    root, tid = tk
    q = _draft(run, tid)
    calls = []

    def fake_sleep(_s):
        calls.append(1)
        if len(calls) == 2:
            tickets.answer(root, tid, q["id"], "Yes", ME, "cli", person=True)

    monkeypatch.setattr("orch.cli_review.time.sleep", fake_sleep)
    code, out, _ = run("review", "wait", tid, q["id"])
    assert code == 0 and out.startswith("Yes (pat, cli,") and len(calls) == 2


def test_link_without_a_server(tk, run):
    code, out, _ = run("review", "link")
    assert code == 0 and "No review page runs. Start it in your terminal: orch review" in out
    code, out, _ = run("review", "link", "--json")
    assert json.loads(out)["running"] is False


# ---------------------------------------------------------------- a design review on cards (ORCH-65)


def test_the_question_text_and_group_reach_the_review_list(tk, run):
    root, tid = tk
    code, out, err = run(
        "ask", tid, "Now: three counts. Proposal: one list.", "--draft", "Home list", "--then", "I build it.",
        "--group", "  Home   look ", "--json", "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err
    q = json.loads(out)
    assert q["group"] == "Home look" and "group" not in q["card"]
    (c,) = [c for c in json.loads(run("review", "list", "--json")[1])["cards"] if c["ticket"] == tid]
    assert c["text"] == "Now: three counts. Proposal: one list." and c["group"] == "Home look"
    assert c["digest"] == _digest(root, tid, "q1")  # the group is not part of what the digest covers


def test_group_goes_only_with_a_card_and_is_short(tk, run):
    _, tid = tk
    code, out, err = run("ask", tid, "Plain?", "--group", "Set", "--by", "agent:x")
    assert code == 2 and "go with a card" in out + err
    code, out, err = _add(run, tid, "--draft", "T", "--then", "x", "--group", "x" * 81)
    assert code == 2 and "at most 80" in out + err


def test_a_draft_card_can_suggest_ok_or_no(tk, run):
    _, tid = tk
    code, out, err = _add(run, tid, "--draft", "T", "--then", "x", "--suggest", "ok")
    assert code == 0, out + err
    assert json.loads(out)["recommended"] == "ok"
    code, out, err = _add(run, tid, "--plan", "P", "--then", "x", "--suggest", "no")
    assert code == 0 and json.loads(out)["recommended"] == "no", out + err
    code, out, err = _add(run, tid, "--draft", "U", "--then", "x", "--suggest", "B")
    assert code == 2 and "ok (approve) or no" in out + err


def test_a_choice_can_show_how_it_is_today(tk, run):
    root, tid = tk
    for n in ("today", "a", "b"):
        (root / f"{n}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + n.encode())
    code, out, err = _add(
        run, tid, "--choose", "Which?", "--before", "today.png", "--option", "A=One:a.png",
        "--option", "B=Two:b.png", "--suggest", "A", "--then", "x",
    )  # fmt: skip
    assert code == 0, out + err
    pv = json.loads(out)["card"]["preview"]
    assert pv["type"] == "options" and pv["before"]["src"].startswith("reviewed/")
    code, out, err = _add(
        run, tid, "--choose", "W2", "--before", "today.png", "--after", "a.png",
        "--option", "A=One", "--option", "B=Two", "--then", "x",
    )  # fmt: skip
    assert code == 2 and "--before FILE" in out + err


def test_a_choice_can_carry_one_file_about_the_whole_question(tk, run):
    """ORCH-4241: `--choose ... --file plan.md`: the plan sits once above the options, not inside option A."""
    root, tid = tk
    (root / "plan.md").write_text("# The plan\n\n- one\n", encoding="utf-8")
    code, out, err = _add(
        run, tid, "--choose", "Which?", "--file", "plan.md", "--option", "A=One", "--option", "B=Two",
        "--then", "x",
    )  # fmt: skip
    assert code == 0, out + err
    card = json.loads(out)["card"]
    assert card["preview"]["file"]["type"] == "doc" and all(
        "preview" not in o for o in card["preview"]["options"]
    )
    wire = review.wire_card(card, {f: i for i, f in enumerate(review.card_files_of(card))})
    assert "file" not in wire["preview"]  # the phone shows the options only for now


def test_the_phone_card_leaves_out_the_today_picture():
    ref = "reviewed/aaaaaaaaaaaa/"
    opts = [
        {"id": "A", "title": "One", "preview": {"type": "img", "src": ref + "a.png"}},
        {"id": "B", "title": "Two"},
    ]
    before = {"type": "img", "src": ref + "t.png"}
    card = {
        "kind": "choice",
        "title": "T",
        "then": "x",
        "preview": {"type": "options", "before": before, "options": opts},
    }
    files = review.card_files_of(card)
    assert files == ["reviewed/aaaaaaaaaaaa/a.png"]
    wire = review.wire_card(card, {f: i for i, f in enumerate(files)})
    assert "before" not in wire["preview"] and wire["preview"]["options"][0]["preview"]["src"] == {"file": 0}


def test_a_typed_comment_from_the_page_is_kept_with_the_answer(tk, run, person_grant):
    # the dashboard turns the page's {text, pins} into {words: {text}, pins} (actions._review_answer)
    root, tid = tk
    q = _draft(run, tid)
    note = json.dumps({"words": {"text": "Make the rows taller."}, "pins": []})
    person_grant(root)  # the signed-in dashboard hands its call a person grant (ORCH-582)
    code, out, err = run(
        "review",
        "answer",
        tid,
        q["id"],
        "--verdict",
        "talk",
        "--note",
        note,
        "--via",
        "dashboard",
        "--by",
        ME,
    )
    assert code == 0, out + err
    saved = next(x for x in tickets.load(root, tid)["questions"] if x["id"] == q["id"])
    assert saved["decision"]["action"] == "send_back" and saved["via"] == "dashboard"
    assert saved["decision"]["words"]["text"] == "Make the rows taller."
    assert "Make the rows taller." in saved["answer"]


def test_a_card_carries_links_and_option_descriptions(tk, run):
    root, tid = tk
    code, out, err = _add(
        run, tid, "--choose", "Which?", "--option", "A=One", "--option", "B=Two",
        "--describe", "A=Keeps the menu as it is", "--ref", "Mockup=http://127.0.0.1:8780/home.html",
        "--ref", "Issue=https://example.com/issues/12", "--then", "x",
    )  # fmt: skip
    assert code == 0, out + err
    q = json.loads(out)
    assert q["card"]["preview"]["options"][0]["text"] == "Keeps the menu as it is"
    assert "text" not in q["card"]["preview"]["options"][1]
    assert q["links"] == [
        {"label": "Mockup", "url": "http://127.0.0.1:8780/home.html"},
        {"label": "Issue", "url": "https://example.com/issues/12"},
    ]
    (c,) = [c for c in json.loads(run("review", "list", "--json")[1])["cards"] if c["ticket"] == tid]
    assert c["links"] == q["links"] and c["digest"] == _digest(root, tid, "q1")
    saved = tickets.load(root, tid)["questions"][0]
    assert tickets.question_digest(saved) != tickets.question_digest(
        {**saved, "links": []}
    )  # links are shown


@pytest.mark.parametrize(
    "extra",
    [
        ["--draft", "T", "--then", "x", "--ref", "Mockup=javascript:alert(1)"],
        ["--draft", "T", "--then", "x", "--ref", "no-equals"],
        ["--draft", "T", "--then", "x", *sum([["--ref", f"L{i}=https://e.com/{i}"] for i in range(6)], [])],
        ["--draft", "T", "--then", "x", "--describe", "A=x"],
        ["--choose", "T", "--option", "A=One", "--option", "B=Two", "--describe", "Z=x", "--then", "x"],
    ],
)
def test_links_and_descriptions_are_checked(tk, run, extra):
    _, tid = tk
    code, out, err = _add(run, tid, *extra)
    assert code == 2, out + err


def test_answer_on_a_card_answered_elsewhere_says_so_and_changes_nothing(tk, run):
    """ORCH-921: the page still shows a question that was answered in the terminal (the phone, another
    tab). Its answer with the digest it was shown must not become a second, opposite answer: refused as
    decided, saying what was answered, by whom and when, like a Check card since ORCH-548."""
    root, tid = tk
    code, out, _ = _add(
        run, tid, "--choose", "Which?", "--option", "A=One", "--option", "B=Two", "--then", "x"
    )
    qid = json.loads(out)["id"]
    shown = _digest(root, tid, qid)  # the open card as the page showed it
    code, out, err = run(
        "review", "answer", tid, qid, "--verdict", "ok", "--picked", "A", "--by", "human:sam"
    )
    assert code == 0, out + err
    before = tickets.load(root, tid)["questions"]
    code, out, err = run(
        *("review", "answer", tid, qid, "--verdict", "ok", "--picked", "B"),
        *("--digest", shown, "--by", ME, "--json"),
    )
    assert code == 2, out + err
    res = json.loads(out)
    assert res["code"] == "decided"
    assert "answered already" in res["error"] and "sam" in res["error"] and "Use A" in res["error"]
    assert tickets.load(root, tid)["questions"] == before  # no q2, no replaced_by


def test_change_from_the_terminal_without_a_shown_card_still_replaces(tk, run):
    """A person who chooses to change an answer (no shown card, no digest) still gets a new answer."""
    root, tid = tk
    code, out, _ = _add(
        run, tid, "--choose", "Which?", "--option", "A=One", "--option", "B=Two", "--then", "x"
    )
    qid = json.loads(out)["id"]
    run("review", "answer", tid, qid, "--verdict", "ok", "--picked", "A", "--by", "human:sam")
    code, out, err = run(
        "review", "answer", tid, qid, "--verdict", "ok", "--picked", "B", "--by", ME, "--json"
    )
    assert code == 0, out + err
    assert json.loads(out)["decision"]["replaces"] == qid


def test_change_with_the_shown_card_is_said_out_loud(tk, run):
    """ORCH-7038: Change on an answered card in the chat sends the card it showed and --change: a new answer
    that replaces the old one. Without an answer, with another card's digest or twice it is refused."""
    root, tid = tk
    code, out, _ = _add(
        *(run, tid, "--choose", "Which?", "--option", "A=One", "--option", "B=Two", "--then", "x"),
        by="agent:claude",
    )
    qid = json.loads(out)["id"]
    shown = _digest(root, tid, qid)

    def change(pick, digest):
        code, out, _ = run(
            *("review", "answer", tid, qid, "--verdict", "ok", "--picked", pick, "--change"),
            *("--digest", digest, "--by", ME, "--json"),
        )
        return code, json.loads(out)

    code, res = change("B", shown)
    assert code == 2 and res["code"] == "changed" and "no answer to change" in res["error"]
    run("review", "answer", tid, qid, "--verdict", "ok", "--picked", "A", "--digest", shown, "--by", ME)
    row = json.loads(run("review", "list", "--answered", "--json")[1])[0]
    assert (row["digest"], row["card_kind"]["kind"]) == (shown, "question")  # what the page sends back
    assert row["change"] is True and row["options"] == ["A", "B"]
    code, res = change("B", "0" * 64)
    assert code == 2 and res["code"] == "changed"
    code, res = change("B", row["digest"])
    assert code == 0 and res["decision"]["replaces"] == qid and res["decision"]["picked"] == "B"
    code, res = change("A", shown)
    assert code == 2 and "already replaced" in res["error"]
    rows = json.loads(run("review", "list", "--answered", "--json")[1])
    assert [(r["key"], r.get("change")) for r in rows if r["key"] == qid] == [(qid, None)]


@pytest.mark.parametrize(
    "q",
    [
        {"answer": None},
        {"kind": "relay:request"},
        {"action": {"merge": "x"}},
        {"card": {"kind": "run"}},
        {"card": {"kind": "link"}},
        {"itself": {"by": "orch"}},
        {"decision": {"replaced_by": "q2"}},
    ],
)
def test_what_acted_or_went_elsewhere_is_never_offered_to_change(tmp_path, q):
    base = {"id": "q1", "text": "Which?", "answer": "A", "decision": {"action": "use"}}
    assert review.can_change(tmp_path, base) and not review.can_change(tmp_path, {**base, **q})


@pytest.mark.parametrize(
    ("by", "ok"),
    [(None, True), (ME, True), ("agent:claude", True), ("agent:unknown", True)]
    + [("agent:release-keeper", False), ("agent:merge-queue", False), ("orch", False)],
)
def test_only_what_a_helper_or_a_person_asked_is_offered_to_change(tmp_path, by, ok):
    q = {"id": "q1", "text": "Which?", "answer": "A", "decision": {"action": "use"}, "asked_by": by}
    assert review.can_change(tmp_path, q) is ok


def test_deploy_now_is_never_said_to_be_changed(tk, run):
    """ORCH-7038, found by the security review: the keeper acts on the answer to its own card, so a Change to
    Later that is saved but not obeyed would still deploy. It is not offered, and refused when it is sent."""
    from orch import releasekeeper

    root, tid = tk
    options = ["Deploy now", "Already deployed", "Later"]
    qid = tickets.ask(root, tid, "Put release 7 live?", options, "Deploy now", releasekeeper.BY)[1]["id"]
    shown = _digest(root, tid, qid)
    answer = ("review", "answer", tid, qid, "--verdict", "ok", "--digest", shown, "--by", ME, "--json")
    assert run(*answer, "--picked", "Deploy now")[0] == 0
    row = next(r for r in json.loads(run("review", "list", "--answered", "--json")[1]) if r["key"] == qid)
    assert "change" not in row
    code, out, _ = run(*answer, "--picked", "Later", "--change")
    assert code == 2 and json.loads(out)["error"] == review.PROGRAM_ASKED
    t = tickets.load(root, tid)
    assert len(t["questions"]) == 1 and releasekeeper.deploy_answer(t, 7, qid) == "Deploy now"


def test_a_changed_answer_keeps_who_asked(tk, run):
    """Who asked says who may answer (the dashboard's owner-only cards): a changed answer never loses it."""
    root, tid = tk
    qid = tickets.ask(root, tid, "Which?", ["A", "B"], "A", "agent:claude")[1]["id"]
    review.decide(root, tid, qid, "ok", "A", by=ME, via="dashboard")
    new = review.change(root, tid, qid, "ok", "B", by=ME, via="dashboard")
    assert new["asked_by"] == "agent:claude"


def test_note_pins_in_whole_millionths_are_kept_as_parts():
    """ORCH-2517: a phone sends a pin's spot as x_e6 / y_e6 (whole millionths); orch keeps it as before."""
    n = review._note({"pins": [{"n": 1, "x_e6": 420000, "y_e6": 180000, "text": "Here"}]})
    assert n["pins"] == [{"n": 1, "on": "", "x": 0.42, "y": 0.18, "text": "Here"}]
    old = review._note({"pins": [{"n": 1, "x": 0.42, "y": 0.18, "text": "Here"}]})
    assert old["pins"] == n["pins"]
    for bad in (
        {"n": 1, "x_e6": 420000, "y_e6": 180000, "x": 0.9, "y": 0.9},  # both forms
        {"n": 1, "x_e6": 420000, "y": 0.18},  # a mix
        {"n": 1, "x_e6": 0.42, "y_e6": 0.18},  # not whole
        {"n": 1, "x_e6": "420000", "y_e6": "180000"},
    ):
        assert review._note({"pins": [bad]})["pins"][0]["x"] is None, bad


def test_the_review_list_names_what_the_number_counts_without_a_card(tk, run):
    """ORCH-3569: the Review page said '14 things need you' (its 'Also waiting' rows: helpers that could not
    start) while `orch review list` said 3. The list names the same items as the one needs-you number."""
    root, tid = tk
    code, out, _ = run("ticket", "status", tid, "active", "--by", "agent:x")
    assert code == 0, out
    tickets.wait_for_start(root, tid, "The agent did not start", "agent:x")
    assert json.loads(run("review", "list", "--json")[1])["cards"] == []  # no card: the dashboard's read
    code, text, _ = run("review", "list")
    assert text.startswith("1 thing waits on you.") and "Also waiting for you" in text
    assert "Helper could not start." in text and "Home layout" in text
    items = json.loads(run("counts", "--json")[1])["needs_you"]["items"]
    assert [(i["ticket"], i.get("start")) for i in items] == [(tid, True)]


def test_the_review_list_counts_once(tk, run, monkeypatch):
    """The Spaces line and "Also waiting for you" each worked out the whole count: orch review list took 2 s
    with 200 cards."""
    from orch import counts

    _, tid = tk
    _draft(run, tid)
    calls = []
    now = counts.now
    monkeypatch.setattr(counts, "now", lambda root: calls.append(1) or now(root))
    assert run("review", "list")[1].startswith("1 thing waits on you.")
    assert len(calls) == 1
    run("review", "list", "--json")
    assert len(calls) == 1  # the dashboard's read never counts


def test_the_result_cards_share_one_look_at_the_ticket_files(tk, run, monkeypatch):
    """Every result card asked for its sub-tickets twice and each question looked at every ticket file: half
    the time of orch review list with 23 results and 2,000 tickets."""
    from orch import review, ticketindex

    root, tid = tk
    run("ticket", "status", tid, "review", "--by", "agent:x")
    looks = []
    look = ticketindex._look
    monkeypatch.setattr(ticketindex, "_look", lambda root: looks.append(1) or look(root))
    assert [c["kind"] for c in review.stack(root)] == ["check"]
    assert len(looks) == 1
    looks.clear()
    assert len(review.stack.__wrapped__(root)) == 1 and len(looks) > 1  # without it: one look per question


def test_a_carded_ticket_is_not_also_waiting(tk, run):
    root, tid = tk
    _draft(run, tid)
    got = json.loads(run("review", "list", "--json")[1])
    assert [c["ticket"] for c in got["cards"]] == [tid]
    text = run("review", "list")[1]
    assert text.startswith("1 thing waits on you.") and "Also waiting" not in text
    assert json.loads(run("counts", "--json")[1])["needs_you"]["count"] == 1


def test_a_result_the_reviewer_left_is_a_result_not_stopped_work(tk, run, monkeypatch):
    """ORCH-5711: 26 results the Reviewer left for the person were listed as "Work stopped."."""
    from orch import counts

    root, tid = tk
    items = [{"ticket": tid, "question": None, "stopped": counts.UNSURE, "row": f"core:unsure:{tid}"}]
    monkeypatch.setattr(counts, "now", lambda r: {"needs_you": {"items": items}})
    text = run("review", "list")[1]
    assert "A result to review." in text and "Work stopped" not in text
    items[0]["stopped"] = "helper:idle"
    assert "Work stopped." in run("review", "list")[1]


def test_a_card_belongs_to_a_step_and_stays_open_when_the_step_is_finished(tk, run):
    """ORCH-5881: helpers tie a card to its step with --check, as a plain question; it was refused."""
    root, tid = tk
    assert run("check", "add", tid, "Build the block", "--by", "agent:x")[0] == 0
    code, out, err = _add(run, tid, "--draft", "Block", "--then", "I build it.", "--check", "c1")
    assert code == 0, out + err
    assert tickets.checks_of(json.loads(out)) == ["c1"]
    assert run("check", "done", tid, "c1", "--note", "built", "--by", "agent:x")[0] == 0
    (q,) = tickets.load(root, tid)["questions"]
    assert q["answer"] is None, "a card the person has not looked at is never taken back by a finished step"


def test_a_card_never_marks_its_step_wont_do(tk, run):
    """ORCH-5881: only the plain won't-do question does that; a card's buttons carry a helper's own words."""
    root, tid = tk
    assert run("check", "add", tid, "Build the block", "--by", "agent:x")[0] == 0
    code, out, err = run(
        "ask", tid, "Mark step c1 as won't do?", "--choose", "Step", "--option", "yes=Yes",
        "--option", "keep=No, keep the step", "--then", "I go on.",
        "--check", "c1", "--json", "--by", "agent:x",
    )  # fmt: skip
    assert code == 0, out + err
    assert not tickets.wont_do_yes(json.loads(out), "yes")


def test_words_typed_with_a_pick_reach_the_helper_everywhere(tk, run, person_grant, monkeypatch):
    """ORCH-6503: a pick with typed words saves the pick as the answer and the words in decision.words. The
    words can overrule the pick, so every text a helper reads says both."""
    from orch import runs_live

    root, tid = tk
    _two_questions(run, tid)
    monkeypatch.setattr(runs_live, "pass_answer", lambda *a, **k: None)
    person_grant(root)
    words = "just skip the report\nand continue"
    code, out, err = run(
        "review", "answer", tid, "q1", "--verdict", "ok", "--picked", "B",
        "--note", json.dumps({"text": words}), "--by", ME,
    )  # fmt: skip
    assert code == 0, out + err
    q = tickets.load(root, tid)["questions"][0]
    assert q["answer"] == "B"  # what code matches against the options stays as it was
    told = "B (in their words: just skip the report and continue)"
    assert tickets.answer_words(q) == told
    assert runs_live._answer_words(root, tid, q).endswith(f": {told}")
    run("review", "answer", tid, "q2", "--verdict", "ok", "--picked", "A", "--by", ME)
    _, out, _ = run("ticket", "show", tid)  # also once a newer answer is the one that applies now
    assert f"Answered q1: First? - {told}" in out and "Answered q2: Second? - A (" in out


def test_words_that_are_the_answer_are_not_said_twice():
    d = {"changes": ["Shorter title."], "words": {"text": "Shorter title."}}
    q = {"answer": "Send back for changes: Shorter title.", "decision": d}
    assert tickets.answer_words(q) == q["answer"]
    q = {"answer": "Use Deploy now", "decision": {"changes": [], "words": {"text": "no"}}}
    assert tickets.answer_words(q) == "Use Deploy now (in their words: no)"
    fake = "sk-ant-api03-" + "aB3dE5gH7jK9mN1pQ" * 4
    q = {"answer": "B", "decision": {"words": {"text": f"use {fake} for it"}}}
    assert tickets.answer_words(q) == "B (in their words: use [key] for it)"
    assert tickets.answer_words({"answer": "Yes"}) == "Yes"
