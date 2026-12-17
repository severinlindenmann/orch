"""The Files page on a hard workspace (ORCH-4414), in a headless browser: not part of the normal test run.

    python tests/stress_page.py <folder made by stress_files.py> [--shots <folder>]

Needs Playwright (the browse add-on's environment has it). Starts the Files server on the folder, opens the page
and prints one JSON line: ms to the first list, to open the 20,000-file folder, rows in the page, a search typed
letter by letter, 40 arrow-key steps, the grid view of the big folder and the From tickets gallery.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "workspace" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "e2e"))

import headless

from orch_files.server import make_server

FLAT = "Exports/camera-2026"


def run(root: Path, shots: Path | None) -> dict:
    from playwright.sync_api import sync_playwright

    srv = make_server(root, 0, background=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    out: dict = {}
    try:
        with sync_playwright() as p:
            b = headless.launch(p.chromium)  # the shared start: no keychain window (ORCH-615)
            pg = b.new_context(viewport={"width": 1280, "height": 860}, bypass_csp=True).new_page()
            errors: list[str] = []
            pg.on("pageerror", lambda e: errors.append(str(e)))

            def until(js: str, timeout: float = 60_000) -> float:
                t = time.perf_counter()
                pg.wait_for_function(js, timeout=timeout)
                return round((time.perf_counter() - t) * 1000)

            t = time.perf_counter()
            pg.goto(base)
            pg.wait_for_function(
                "document.querySelectorAll('#files-list [role=option]').length > 0", timeout=60_000
            )
            out["first_list_ms"] = round((time.perf_counter() - t) * 1000)
            t = time.perf_counter()
            pg.goto(base + "?open=" + FLAT)
            try:
                pg.wait_for_function(
                    "document.querySelector('#files-count')?.textContent.includes('file')"
                    " && document.querySelectorAll('#files-list [role=option]').length > 10",
                    timeout=60_000,
                )
                out["open_flat_ms"] = round((time.perf_counter() - t) * 1000)
            except Exception as e:  # noqa: BLE001 - a measure, the number says it failed
                out["open_flat_ms"] = "failed: " + type(e).__name__
            out["flat_rows_in_page"] = pg.evaluate(
                "document.querySelectorAll('#files-list [role=option]').length"
            )
            out["flat_count_text"] = pg.evaluate("document.querySelector('#files-count')?.textContent")
            if shots:
                pg.screenshot(path=str(shots / "flat-1280.png"))
            t = time.perf_counter()
            for _ in range(4):  # scroll to the end four times: the next pages come in
                pg.evaluate(
                    "(() => { const l = document.querySelector('#files-list'); l.scrollTop = l.scrollHeight; })()"
                )
                pg.wait_for_timeout(300)
            out["rows_after_4_scrolls"] = pg.evaluate(
                "document.querySelectorAll('#files-list [role=option]').length"
            )
            out["scroll_4_ms"] = round((time.perf_counter() - t) * 1000)
            pg.click("#files-head button[aria-label='Sort by name']")
            pg.wait_for_function(
                "document.querySelector('#files-list [role=option] .files-name span')?.textContent.includes('19999')",
                timeout=30_000,
            )
            out["sort_name_desc_first"] = pg.evaluate(
                "document.querySelector('#files-list [role=option] .files-name span').textContent"
            )
            pg.click("#files-head button[aria-label='Sort by name']")
            pg.wait_for_function(
                "document.querySelector('#files-list [role=option] .files-name span')?.textContent.includes('00000')",
                timeout=30_000,
            )
            pg.evaluate("document.querySelector('#files-list').scrollTop = 0")
            pg.focus("#files-list")
            t = time.perf_counter()
            for _ in range(40):
                pg.keyboard.press("ArrowDown")
            pg.evaluate("new Promise(r => requestAnimationFrame(() => r()))")
            out["arrow_40_ms"] = round((time.perf_counter() - t) * 1000)
            out["selected_after_arrows"] = pg.evaluate(
                "[...document.querySelectorAll('#files-list [role=option]')].findIndex(n => n.getAttribute('aria-selected') === 'true')"
            )
            t = time.perf_counter()
            pg.click("[data-view=grid]")
            pg.wait_for_function("document.querySelector('#files-list .result-grid')", timeout=60_000)
            pg.evaluate("new Promise(r => requestAnimationFrame(() => r()))")
            out["grid_flat_ms"] = round((time.perf_counter() - t) * 1000)
            out["grid_cards_in_page"] = pg.evaluate("document.querySelectorAll('#files-list .result').length")
            pg.click("[data-view=list]")
            pg.goto(base)
            pg.wait_for_function(
                "document.querySelectorAll('#files-list [role=option]').length > 0", timeout=60_000
            )
            t = time.perf_counter()
            pg.click("#files-q")
            for ch in "invoice":
                pg.keyboard.type(ch, delay=40)
            until(
                "/ of |found/.test(document.querySelector('#files-count').textContent) && document.querySelector('#files-list [role=option]')"
            )
            out["type_search_ms"] = round((time.perf_counter() - t) * 1000)
            out["search_count_text"] = pg.evaluate("document.querySelector('#files-count')?.textContent")
            t = time.perf_counter()
            pg.goto(base + "?place=tickets")
            pg.wait_for_function(
                "document.querySelectorAll('#files-gallery .files-sec').length > 0", timeout=60_000
            )
            out["gallery_ms"] = round((time.perf_counter() - t) * 1000)
            out["tree_nodes"] = pg.evaluate("document.querySelectorAll('#files-tree .files-noderow').length")
            # open every folder of Customers in the tree: 2,000 folders
            t = time.perf_counter()
            pg.goto(base + "?open=Customers/region-1")
            pg.wait_for_function(
                "document.querySelectorAll('#files-list [role=option]').length > 0", timeout=60_000
            )
            out["open_region_ms"] = round((time.perf_counter() - t) * 1000)
            out["tree_nodes_region_open"] = pg.evaluate(
                "document.querySelectorAll('#files-tree .files-noderow').length"
            )
            t = time.perf_counter()
            pg.click("#files-q")
            pg.keyboard.type("coffee", delay=40)
            until("/ of |found/.test(document.querySelector('#files-count').textContent)")
            out["type_search_tree_open_ms"] = round((time.perf_counter() - t) * 1000)
            if shots:
                pg.set_viewport_size({"width": 1920, "height": 1080})
                pg.goto(base + "?q=invoice")
                pg.wait_for_timeout(1500)
                pg.screenshot(path=str(shots / "search-1920.png"))
                pg.set_viewport_size({"width": 390, "height": 844})
                pg.goto(base + "?open=" + FLAT)
                pg.wait_for_timeout(1500)
                pg.screenshot(path=str(shots / "flat-390.png"))
            out["page_errors"] = errors[:5]
            b.close()
    finally:
        srv.indexer.stop.set()
        srv.shutdown()
        srv.server_close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--shots")
    a = ap.parse_args()
    shots = Path(a.shots) if a.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    print(json.dumps(run(Path(a.folder), shots), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
