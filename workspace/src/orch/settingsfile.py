"""What is wrong with `.orch/config.toml`, in plain words: a file orch cannot read (`problem`), and values
orch does not use because they have the wrong type or are out of range (`ignored`). For `orch doctor`,
`orch restart` and the dashboard; both only read (ORCH-5110)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

from orch import config

FILE = ".orch/config.toml"
_LINE = re.compile(r"\(at line (\d+), column \d+\)")


def problem(root: Path) -> dict | None:
    """{"file", "line" (None: unknown), "text", "fix"} when the settings file is there but cannot be read."""
    p = config.path(root)
    line = None
    try:
        if not p.is_file():
            return None
        doc = tomllib.loads(p.read_text(encoding="utf-8-sig"))
        for name in config.SECTIONS:  # a section written as a key: every command refuses it (ORCH-5048)
            if name in doc and not isinstance(doc[name], dict):
                return {
                    "file": FILE,
                    "line": None,
                    "text": f"The settings file {FILE} cannot be read: {name} is a section, not a setting.",
                    "fix": f"Write [{name}] on its own line and its settings below it, or remove the line.",
                }
        return None
    except UnicodeDecodeError:
        why, fix = "it is not saved as UTF-8", "Open it in a text editor and save it as UTF-8."
    except tomllib.TOMLDecodeError as e:
        m = _LINE.search(str(e))
        if m:
            line = int(m[1])
            why, fix = f"line {line} is not valid", f"Correct line {line}, or remove the line you added last."
        else:
            why, fix = "its last line is not complete", "Complete it, or remove the line you added last."
    except OSError as e:
        why = e.strerror or type(e).__name__
        fix = "Close the program that holds it, or allow your user to read it."
    return {
        "file": FILE,
        "line": line,
        "text": f"The settings file {FILE} cannot be read: {why}.",
        "fix": fix,
    }


def _whole(lo: int, hi: int | None = None):
    words = f"a whole number from {lo} to {hi}" if hi is not None else f"a whole number, {lo} or more"
    return lambda v: type(v) is int and v >= lo and (hi is None or v <= hi), words


def _one_of(*names: str):
    return lambda v: isinstance(v, str) and v in names, "one of " + ", ".join(f'"{n}"' for n in names)


def _parsed(parse, words: str):
    def ok(v) -> bool:
        try:
            parse(v)
        except config.Refused:
            return False
        return True

    return lambda v: isinstance(v, str) and ok(v), words


_SWITCH = (lambda v: isinstance(v, bool), "true or false, without quotes")
_TEXT = (lambda v: isinstance(v, str), "a text in quotes")


def _span(r: range):
    return _whole(r[0], r[-1])


def checks() -> dict[tuple[str, str], tuple]:
    """{(section, key): (is this value used, what it must be)} for the settings orch keeps in the file. The
    rules are those of the getters (config, procs, challenger, releasekeeper, devexpert, unblock)."""
    from orch import challenger, devexpert, look, procs, releasekeeper

    names = "a comma separated list in quotes"
    out: dict[tuple[str, str], tuple] = {
        ("workspace", "agent"): _TEXT,
        ("workspace", "code"): (
            lambda v: isinstance(v, str) and bool(config.CODE_RE.match(v)),
            "2 to 4 capital letters or digits in quotes",
        ),
        ("workspace", "name"): (
            lambda v: isinstance(v, str) and len(v) <= config.MAX_WS_NAME,
            f"a text of at most {config.MAX_WS_NAME} characters in quotes",
        ),
        ("workspace", "description"): (
            lambda v: isinstance(v, str) and len(v) <= config.MAX_WS_DESCRIPTION,
            f"a text of at most {config.MAX_WS_DESCRIPTION} characters in quotes",
        ),
        ("workspace", "tags"): _parsed(
            config._parse_tags, f"{names}, at most {config.MAX_WS_TAGS} short words"
        ),
        ("workspace", "protected_machines"): _parsed(config._parse_protected, f"{names} of machine names"),
        ("workspace", "ios_builds"): _one_of(*config.IOS_BUILDS),
        ("workspace", "helpers_priority"): _one_of(*config.HELPERS_PRIORITY),
        ("workspace", "icon"): (lambda v: v in look.ICON_IDS, "an icon orch has"),
        ("workspace", "color"): (lambda v: v in look.COLOR_IDS, "a colour orch has"),
        ("workspace", "live_idle_minutes"): _whole(1),
        ("workspace", "live_max"): (
            lambda v: type(v) is int and (v == 0 or v in config.LIVE_MAX_CHOICES),
            f"a whole number from {min(config.LIVE_MAX_CHOICES)} to {config.HELPERS_MOST} (0: no limit)",
        ),
        ("workspace", "auto_max"): _span(config.AUTO_MAX_CHOICES),
        ("workspace", "background_max"): _whole(1, procs.BG_MAX_MOST),
        ("workspace", "background_load"): (lambda v: type(v) in (int, float) and v > 0, "a number above 0"),
        ("workflow", "reviewer_kinds"): _parsed(
            config._parse_kinds, f"{names}, from {', '.join(config.REVIEWER_KINDS_ALLOWED)}"
        ),
        ("workflow", "reviewer_mode"): _one_of(*config.REVIEWER_MODES),
        ("workflow", "sort"): _one_of(*config.SORT_MODES),
        ("workflow", "sort_on"): _parsed(
            config._parse_sort_on, f"{names}, from {', '.join(config.SORT_ON_SOURCES)}"
        ),
        ("workflow", "sort_sure"): (
            lambda v: (
                type(v) is int
                and config.SORT_SURE_MIN <= v <= config.SORT_SURE_MAX
                or _parsed(config._parse_sort_sure, "")[0](v)
            ),
            'a number from 50 to 100, or a text like "80, phone:70"',
        ),
        ("workflow", "evidence_challenger"): _one_of(*challenger.MODES),
        ("workflow", "evidence_challenger_call"): _TEXT,
        ("workflow", "prepare_daily_limit"): _whole(0, config.MAX_PREPARE_DAILY_LIMIT),
        ("workflow", "dispatcher_helpers"): _span(config.DISPATCHER_HELPERS_CHOICES),
        ("workflow", "ready_low"): _span(config.READY_LOW_CHOICES),
        ("workflow", "ready_fill"): _span(config.READY_FILL_CHOICES),
        ("workflow", "budget_cap_percent"): _span(config.BUDGET_CAP_CHOICES),
        **{
            ("workflow", k): (
                lambda v: v == "none" or type(v) is int and v in config.WORK_LIMIT_CHOICES,
                f'a whole number from 1 to {config.WORK_LIMIT_CHOICES[-1]}, or "none" (no limit)',
            )
            for k in config.WORK_LIMITS
        },
        ("spaces", "max_helpers"): _span(config.SPACE_HELPERS_CHOICES),
        ("record", "keep_days"): (lambda v: type(v) is int, "a whole number of days"),
        ("record", "max_mb"): (lambda v: type(v) is int, "a whole number of MB"),
        **{(*k.split(".", 1),): (lambda v: type(v) is int, "a whole number") for k in config.DATA_KEYS},
        ("github", "dev_expert"): _TEXT,
        ("github", "dev_expert_repo"): (
            lambda v: isinstance(v, str) and (not v.strip() or bool(devexpert.REPO_RE.match(v.strip()))),
            "owner/name in quotes",
        ),
        ("github", "unblock"): _TEXT,
        ("github", "unblock_merge"): _SWITCH,
        ("github", "unblock_bases"): (_TEXT[0], names),
        ("notify", "quiet"): (
            lambda v: isinstance(v, str) and (v == "off" or bool(config._QUIET.match(v))),
            'a start and an end like "22:00-07:00"',
        ),
    }
    for section, keys in {
        "workflow": (
            "agents_may_finish reviewer auto_reviewer away reviewer_answers reviewer_look release_merge "
            "decision_first prepare_on_save dispatcher watchdog"
        ),
        "focus": "live_session session_typing terminal_typing",
        "insights": "share_counts share_names",
        "diag": "report_tickets",
        "notify": " ".join(config.NOTIFY_KINDS),
    }.items():
        out.update({(section, k): _SWITCH for k in keys.split()})
    out.update({("models", k): _one_of(*config.MODEL_RULE_CHOICES) for k in config.MODEL_KINDS})
    out.update({(*k.split(".", 1),): _TEXT for k in releasekeeper.SETTING_KEYS})
    return out


def ignored(root: Path) -> list[dict]:
    """[{"key", "text", "fix"}] for every value in the file that orch does not use. The value itself is never
    repeated. [] while the file cannot be read (`problem` says that)."""
    try:
        data = config.read(root)
    except (config.Refused, OSError):
        return []
    out = []
    for (section, key), (ok, words) in checks().items():
        table = data.get(section)
        if isinstance(table, dict) and key in table and not ok(table[key]):
            out.append(
                {
                    "key": f"{section}.{key}",
                    "text": f"orch does not use {key} under [{section}] in {FILE}: it must be {words}.",
                    "fix": "Correct that line, or remove it.",
                }
            )
    return out
