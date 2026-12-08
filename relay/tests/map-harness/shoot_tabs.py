"""Every relay admin tab of one harness scenario at 1280 and 390 px (ORCH-3440, the scale check).

    uv run --with playwright==1.64.1 python shoot_tabs.py <harness-url> <out-dir> [scenario] [tag]

Per tab: a viewport picture (what the admin sees first) and a full-page picture (capped at 16,000 px tall), plus
`metrics.json` with the page height, the number of rows/elements and the time to the first heading, so a later
build can show the numbers going down. Default scenario: s7 (100 workspaces, 10,000 people, 300 phones).
"""

import json
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "e2e"))
import headless  # noqa: E402 - the keychain options (ORCH-615)

BASE, OUT = sys.argv[1].rstrip("/"), Path(sys.argv[2])
KEY = sys.argv[3] if len(sys.argv) > 3 else "s7"
TAG = sys.argv[4] if len(sys.argv) > 4 else "now"
OUT.mkdir(parents=True, exist_ok=True)
TABS = ["overview", "messages", "problems", "groups", "rules", "phones", "people", "config", "webhooks",
        "subscribers", "signatures", "add"]
if os.environ.get("TABS"):  # e.g. TABS=people for one tab; SKIP=people leaves a tab out (a page that freezes)
    TABS = os.environ["TABS"].split(",")
TABS = [t for t in TABS if t not in os.environ.get("SKIP", "").split(",")]
MAX_H = 16000

metrics = {}
with sync_playwright() as p:
    browser = headless.launch(p.chromium)
    for width, height in ((1280, 900), (390, 844)):
        ctx = browser.new_context(viewport={"width": width, "height": height}, color_scheme="dark",
                                  reduced_motion="reduce", device_scale_factor=1 if width > 400 else 2)
        for tab in TABS:
            page = ctx.new_page()
            page.goto(f"{BASE}/s/{KEY}")
            page.wait_for_url("**/admin#overview")
            page.wait_for_selector("main h1", timeout=60000)
            first = page.inner_text("main h1")
            t0 = time.monotonic()
            page.evaluate(f"location.hash='#{tab}'")
            name = f"{TAG}-{KEY}-{tab}-{width}"
            try:  # a tab that does not draw within 60 s is a finding, not a crash of this script
                page.wait_for_function("([tab, first]) => { const h = document.querySelector('main h1');"
                                       " return h && (tab === 'overview' || h.innerText !== first) }",
                                       arg=[tab, first], timeout=60000)
                page.wait_for_load_state("networkidle")
                page.wait_for_timeout(600)
            except Exception:
                metrics[f"{tab}-{width}"] = {"seconds": None, "note": "did not finish drawing within 60 s"}
                print(name, "did not finish drawing within 60 s", flush=True)
                try:
                    page.screenshot(path=OUT / f"{name}.png", timeout=15000)
                except Exception:
                    pass
                continue  # a frozen page is left open (closing it can hang); browser.close() ends it
            took = round(time.monotonic() - t0, 2)
            m = page.evaluate("""() => ({h: document.documentElement.scrollHeight,
                sw: document.documentElement.scrollWidth, iw: innerWidth,
                nodes: document.querySelectorAll('#app *').length,
                rows: document.querySelectorAll('#app tr, #app li, #app .card-row, #app .connection-row').length,
                search: !!document.querySelector('#app input[type=search], #app input[placeholder*=earch]')})""")
            m["seconds"] = took
            metrics[f"{tab}-{width}"] = m
            try:
                page.screenshot(path=OUT / f"{name}.png", timeout=90000)
                if m["h"] > height:
                    page.screenshot(path=OUT / f"{name}-full.png", full_page=True, timeout=90000,
                                    clip=None if m["h"] <= MAX_H else {"x": 0, "y": 0, "width": width, "height": MAX_H})
            except Exception:
                m["note"] = "the picture took over 90 s"
            print(name, m, flush=True)
            page.close()
        ctx.close()
    browser.close()
(OUT / "metrics.json").write_text(json.dumps(metrics, indent=1))
print("shots in", OUT)
