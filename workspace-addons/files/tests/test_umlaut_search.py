"""ORCH-6586: people type "zuerich" for Zürich; the search found it only as "zürich" and "zurich"."""

import unicodedata

from orch_files import index


def built(tmp_path, files: dict[str, str]):
    (tmp_path / ".orch").mkdir()
    for name, text in files.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    index.refresh(tmp_path)
    return tmp_path


def found(root, q):
    return sorted(i["name"] for i in index.search(root, q)["items"])


def test_ae_oe_ue_find_names_with_umlauts(tmp_path):
    names = ["Preisliste Zürich.md", "Offerte_ZÜRICH_2026.md", "Öl.md", "Bär.md"]
    root = built(tmp_path, dict.fromkeys(names, "x"))
    assert found(root, "zuerich") == ["Offerte_ZÜRICH_2026.md", "Preisliste Zürich.md"]
    assert found(root, "Zuerich preisliste") == ["Preisliste Zürich.md"]
    assert found(root, "baer") == ["Bär.md"]
    for q in ("zürich", "zurich"):  # as before
        assert found(root, q) == ["Offerte_ZÜRICH_2026.md", "Preisliste Zürich.md"], q


def test_a_name_a_mac_wrote_in_two_parts_is_found_too(tmp_path):
    name = unicodedata.normalize("NFD", "Müller.md")
    assert len(found(built(tmp_path, {name: "x"}), "mueller")) == 1


def test_a_word_in_the_text_is_found_and_its_line_shown(tmp_path):
    root = built(tmp_path, {"a.md": "Erste Zeile\nDas Büro in Zürich zieht um\n", "b.md": "Zurich office\n"})
    hit = index.search(root, "zuerich")["items"]
    assert [(i["name"], i["line"]) for i in hit] == [("a.md", "Das Büro in Zürich zieht um")]


def test_a_plain_ue_finds_no_more_than_before(tmp_path):
    root = built(tmp_path, {"neue Preise.md": "x", "neutral.md": "x", "blue.md": "x", "blume.md": "x"})
    assert found(root, "neue") == ["neue Preise.md"]
    assert found(root, "blue") == ["blue.md"]
