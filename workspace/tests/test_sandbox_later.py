"""Which folders git's own settings name (ORCH-6575): both engines of the helper sandbox close them."""

import subprocess
from pathlib import Path

import pytest

from orch import sandbox_later


@pytest.fixture
def shop(tmp_path) -> Path:
    top = Path(tmp_path, "shöp").resolve()
    top.mkdir()
    subprocess.run(["git", "init", "-q", str(top)], check=True)
    return top


def config(shop: Path, *a: str) -> None:
    subprocess.run(["git", "config", *a], cwd=shop, check=True)


def test_the_hooks_folder_and_every_included_file_are_named_from_where_they_stand(shop):
    (shop / "own").mkdir()
    (shop / "own" / "a.inc").write_text("[include]\n path = b/c.inc\n", encoding="utf-8")
    config(shop, "core.hooksPath", "tools/hooks")
    config(shop, "include.path", "../own/a.inc")
    config(shop, "includeIf.onbranch:x.path", "more/x.inc")
    g = shop / ".git"
    got = sandbox_later.named_in_settings(g, shop, shop)
    assert set(got) == {(shop, "tools"), (shop, "own"), (g, "more")}
    (shop / "own" / "a.inc").write_text("[include]\n path = ../deep/c.inc\n", encoding="utf-8")
    assert (shop, "deep") in sandbox_later.named_in_settings(g, shop, shop)


def test_nothing_named_or_outside_closes_nothing(shop, tmp_path):
    g = shop / ".git"
    assert sandbox_later.named_in_settings(g, shop, shop) == []
    config(shop, "core.hooksPath", str(tmp_path / "elsewhere"))
    assert sandbox_later.named_in_settings(g, shop, shop) == []


@pytest.mark.parametrize("folder", [".", ".git/refs"])
def test_a_folder_the_helper_must_change_refuses_the_start(shop, folder):
    config(shop, "core.hooksPath", folder)
    with pytest.raises(OSError, match="a folder the helper must be able to change"):
        sandbox_later.named_in_settings(shop / ".git", shop, shop)


def test_a_place_in_another_folder_the_helper_writes_is_closed_too(shop, tmp_path):
    other = Path(tmp_path, "other").resolve()
    other.mkdir()
    g = shop / ".git"
    config(shop, "core.hooksPath", str(other / "hooks" / "deep"))
    assert sandbox_later.named_in_settings(g, shop, shop, (shop, other)) == [(other, "hooks")]
    config(shop, "include.path", str(other / "a.inc"))
    assert (other, "a.inc") in sandbox_later.named_in_settings(g, shop, shop, (other,))


@pytest.mark.parametrize("where", ["base", "project", "copies"])
def test_what_cannot_be_closed_in_another_folder_refuses_the_start(shop, tmp_path, where):
    other = Path(tmp_path, "other").resolve()
    (other / "proj" / ".git").mkdir(parents=True)
    copies = Path(tmp_path, "orch-wt").resolve()
    named = {"base": other, "project": other / "proj" / "hooks", "copies": copies / "w-1" / "hooks"}[where]
    config(shop, "core.hooksPath", str(named))
    with pytest.raises(OSError, match="a folder the helper must be able to change"):
        sandbox_later.named_in_settings(shop / ".git", shop, shop, (other,), (copies,))
