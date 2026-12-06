"""ORCH-3032: one login instruction everywhere. Skills, docs, AGENTS.md and the page texts say `orch login` /
`orch login --status`; the retired ways in (printed link, standing bookmark, `/go/`) appear only in a
paragraph that
starts with "Retired", so the texts cannot drift again."""

import re
from pathlib import Path

from orch import pagesession

REPO = Path(__file__).resolve().parents[2]
RETIRED = re.compile(r"dashboard open --print|--print-launch-url|dashboard remote link|/go/<|`/go/`")
# agents never suggest a login token either (the plan retires it; it stays on the login screen until Login 2)
AGENT_ONLY = re.compile(r"orch dashboard token")


def _texts():
    skills = [*REPO.glob("workspace/skills/**/*.md"), *REPO.glob("workspace-addons/*/src/*/skills/**/*.md")]
    docs = [*REPO.glob("docs/*.md")]
    pages = [
        *REPO.glob("workspace-addons/dashboard/src/orch_dashboard/web/*.js"),
        *REPO.glob("workspace-addons/dashboard/src/orch_dashboard/web/pages/*.js"),
        *REPO.glob("workspace-addons/insights/src/orch_insights/web/*.js"),
    ]
    return skills, docs, [REPO / "AGENTS.md"], pages


def _paragraphs(text: str):
    return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]


def test_retired_ways_in_only_in_a_retired_paragraph():
    skills, docs, agents, pages = _texts()
    assert skills and docs and pages
    bad = []
    for f in [*skills, *docs, *agents]:
        for p in _paragraphs(f.read_text(encoding="utf-8")):
            hit = RETIRED.search(p) or (f not in docs and AGENT_ONLY.search(p))
            if hit and not p.startswith("Retired"):
                bad.append(f"{f.relative_to(REPO)}: {hit.group(0)}")
    for f in pages:
        hit = RETIRED.search(f.read_text(encoding="utf-8"))
        if hit:
            bad.append(f"{f.relative_to(REPO)}: {hit.group(0)}")
    assert not bad, bad


def test_skill_docs_and_pages_say_the_same_line():
    line = pagesession.LOGIN_LINE
    assert line == "run orch login in your own terminal, or click Open dashboard in the orch menu"
    assert pagesession.SIGNIN_MSG.startswith("Sign in to ") and line in pagesession.SIGNIN_MSG
    skill = (
        REPO / "workspace-addons/dashboard/src/orch_dashboard/skills/orch-dashboard/SKILL.md"
    ).read_text()
    assert (
        "orch login --status" in skill
        and "Run `orch login` in your own terminal, or click Open dashboard" in skill
    )
    assert "orch login --status" in (REPO / "AGENTS.md").read_text()
    assert "orch login" in (REPO / "docs/dashboard.md").read_text()
    from orch import cli_status

    assert cli_status.LOGIN_LINE == line[0].upper() + line[1:] + "."
