"""A skill = a short SKILL.md read whole at every start + topics/<page>.md read when needed (ORCH-4714)."""

import itertools
import os
import re
import shutil

import pytest

from orch import cardkinds, skillrender, skills, tickets

CORE_MAX = 8192  # bytes: the owner's limit for the text every helper reads at every ticket start
PAGE_MAX = 8192  # a page is one read too
CORE = skills.packaged_skills_dir() / "orch"
RELAY = skills.packaged_skills_dir().parent / "src/orch/builtin/relay/skills/orch-relay"
RELAY_FACTS = ("workspaces", "files", "delegate", "start", "phones", "webhooks")


def _relay_variants():
    yield dict.fromkeys(("connected", *RELAY_FACTS), False)
    for vals in itertools.product([False, True], repeat=len(RELAY_FACTS)):
        yield {"connected": True, **dict(zip(RELAY_FACTS, vals, strict=True))}


def _variants():
    yield "orch", CORE, {}
    for facts in _relay_variants():
        yield "orch-relay", RELAY, facts


def _named_pages(body: str) -> set[str]:
    """The pages the "Before you | Read" table names."""
    rows = [ln for ln in body.splitlines() if ln.startswith("| ") and not ln.startswith("| Before you")]
    return {w for ln in rows for w in re.findall(r"`([a-z]+)`", ln.rsplit("|", 2)[1])}


def test_core_and_pages_stay_short_enough_for_one_read():
    for name, src, facts in _variants():
        body = skillrender.render_skill(src, facts)[0]
        size = len(body.encode("utf-8"))
        assert size <= CORE_MAX, f"{name} SKILL.md is {size} bytes: move the detail to a topics/ page"
        for page, text in skillrender.render_topics(src, facts).items():
            assert len(text.encode("utf-8")) <= PAGE_MAX, f"{name} topics/{page} is too long: split it"


def test_the_table_names_exactly_the_pages_that_are_there():
    for name, src, facts in _variants():
        body = skillrender.render_skill(src, facts)[0]
        there = {p.removesuffix(".md") for p in skillrender.render_topics(src, facts)}
        assert _named_pages(body) == there, f"{name} {facts}"
        if there:
            assert f"`.agents/skills/{name}/topics/<page>.md`" in body


def test_the_numbers_in_the_core_are_the_ones_orch_checks():
    text = (CORE / "SKILL.md").read_text(encoding="utf-8")
    assert f"over {cardkinds.QUESTION_WORDS_MAX} words" in text
    assert f"over {tickets.EVIDENCE_SUMMARY_MAX} characters" in text


def test_install_keeps_the_pages_apart_and_drops_old_ones(tmp_path, proj):
    src = tmp_path / "skill"
    (src / "topics").mkdir(parents=True)
    (src / "SKILL.md").write_bytes(b"head\r\n")
    (src / "topics" / "a.md").write_bytes(b"a\r\n")
    skills.install_skill(proj, "orch-x", src)
    dest = skills.harness_skill(proj, "orch-x")
    assert (dest / "SKILL.md").read_bytes() == b"head\r\n"
    assert (dest / "topics" / "a.md").read_bytes() == b"a\r\n"
    (dest / "extra.txt").write_text("kept")
    (src / "topics" / "a.md").rename(src / "topics" / "b.md")
    skills.install_skill(proj, "orch-x", src)
    assert [p.name for p in (dest / "topics").iterdir()] == ["b.md"]
    assert (dest / "extra.txt").read_text() == "kept"


def test_init_replaces_the_old_long_skill_and_helpers_reach_the_pages(proj, run):
    dest = skills.harness_skill(proj, "orch")
    assert run("init", "--yes")[0] == 0
    shutil.rmtree(dest / "topics")
    (dest / "SKILL.md").write_text("the old long text")
    code, _, err = run("init", "--yes")
    assert code == 0, err
    assert (dest / "SKILL.md").read_bytes() == (CORE / "SKILL.md").read_bytes()
    want = {p.name for p in (CORE / "topics").glob("*.md")}
    for where in (dest, proj / ".agents/skills/orch"):
        assert {p.name for p in (where / "topics").glob("*.md")} == want


def test_relay_pages_follow_what_is_on(proj, monkeypatch):
    skills.install_skill(proj, "orch-relay", RELAY)
    folder = skills.harness_skill(proj, "orch-relay") / "topics"
    facts = dict.fromkeys(("connected", *RELAY_FACTS), True)
    monkeypatch.setattr(skillrender, "facts_for", lambda *a: facts)

    def pages():
        return {p.stem for p in folder.glob("*.md")}

    assert skillrender.render_installed(proj, "relay", RELAY)
    assert {"group", "phones", "webhooks", "workspaces"} <= pages()
    assert not any("{{" in p.read_text(encoding="utf-8") for p in folder.glob("*.md"))
    assert not skillrender.render_installed(proj, "relay", RELAY)  # nothing new: nothing written
    facts = {**facts, "phones": False}
    assert skillrender.render_installed(proj, "relay", RELAY)
    assert "phones" not in pages() and "webhooks" in pages()
    facts = dict.fromkeys(facts, False)
    assert skillrender.render_installed(proj, "relay", RELAY)
    assert pages() == set()


def test_pages_are_never_written_through_a_link(proj, tmp_path, monkeypatch):
    from orch.errors import Refused

    monkeypatch.setattr(skillrender, "facts_for", lambda *a: dict.fromkeys(("connected", *RELAY_FACTS), True))
    dest = skills.harness_skill(proj, "orch-relay")
    dest.mkdir(parents=True)
    other = proj / "elsewhere"
    other.mkdir()
    (other / "mine.md").write_text("mine")
    (dest / "topics").symlink_to(other, target_is_directory=True)
    with pytest.raises(Refused, match="link"):
        skillrender.render_installed(proj, "relay", RELAY)
    assert [(p.name, p.read_text()) for p in other.iterdir()] == [("mine.md", "mine")]


@pytest.mark.parametrize("name", ["SKILL.md", "AGENTS-block.md"])
def test_core_skill_file_exists(name):
    assert (CORE / name).is_file()


@pytest.mark.skipif(os.name != "posix", reason="read-only install folders: POSIX file modes")
def test_install_from_a_read_only_orch_install(tmp_path, proj):
    """One orch installed read-only for every user of a server (fleet): the copy is the workspace's own."""
    src = tmp_path / "skill"
    shutil.copytree(CORE, src)
    for p in (*src.rglob("*"), src):
        os.chmod(p, 0o555 if p.is_dir() else 0o444)
    try:
        skills.install_skill(proj, "orch", src)
        dest = skills.harness_skill(proj, "orch")
        mine = [dest, *dest.rglob("*")]
        assert dest / "topics" in mine and all(os.access(p, os.W_OK) for p in mine)
        skills.install_skill(proj, "orch", src)  # a second install (update) replaces it
    finally:
        for p in (src, *src.rglob("*")):
            os.chmod(p, 0o755 if p.is_dir() else 0o644)
