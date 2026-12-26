"""What orch says names a Settings page that exists ("Settings > Limits > ..."): the names are those of settings.js."""

import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PAGE = ROOT / "workspace-addons/dashboard/src/orch_dashboard/web/pages/settings.js"
SAID = re.compile(r"(?<!System )Settings > ([A-Z][^>\n]*)")
OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _page_names() -> tuple[str, ...]:
    table = re.search(r"const SETTINGS_PAGE_NAMES = \{(.*?)\};", PAGE.read_text(encoding="utf-8"), re.DOTALL)
    return tuple(re.findall(r"\w+:'([^']+)'", table.group(1))) + _addon_page_names()


def _addon_page_names() -> tuple[str, ...]:
    """The one Settings page an add-on brings (settings.js: the add-on whose panel is `phone`), under the name its
    manifest gives it."""
    found = [
        *ROOT.glob("workspace/src/**/orch-addon.toml"),
        *ROOT.glob("workspace-addons/*/**/orch-addon.toml"),
    ]
    pages = [tomllib.loads(p.read_text(encoding="utf-8")).get("dashboard") or {} for p in found]
    return tuple(p["label"] for p in pages if p.get("panel") == "phone")


def _texts(path: Path):
    """(line, text) of every string in the file that is not a docstring."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {
        id(n.body[0].value)
        for n in ast.walk(tree)
        if isinstance(n, OWNERS) and n.body and isinstance(n.body[0], ast.Expr)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value


def test_every_settings_page_a_text_names_exists():
    names = _page_names()
    assert "Limits" in names and "Your helper" in names and "Relay" in names
    said, wrong = 0, []
    for path in [*ROOT.glob("workspace/src/**/*.py"), *ROOT.glob("workspace-addons/*/src/**/*.py")]:
        for line, text in _texts(path):
            for m in SAID.finditer(text):
                said += 1
                if not m.group(1).startswith(names):
                    wrong.append(f"{path.relative_to(ROOT)}:{line}: Settings > {m.group(1)}")
    assert said > 10
    assert not wrong, "\n".join(wrong)
