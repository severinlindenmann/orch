"""Draft pages for ORCH-4619: the real mockup pages plus draft.js. Run: python3 gen.py"""
import json, pathlib, re
H = pathlib.Path(__file__).parent; M = H.parent.parent
def page(src, out, subs=(), drop_scripts=False):
    p = M / src; s = p.read_text()
    for a, b in subs:
        assert a in s, (src, a); s = s.replace(a, b)
    rel = "../../" + p.parent.name + "/"
    s = s.replace('<meta charset="utf-8">', f'<meta charset="utf-8"><base href="{rel}">', 1)
    if 'orch_ui/static/overlay.js' not in s:
        k = "../../../../workspace/src/orch_ui/static/"
        s = s.replace('</head>', f'<script src="{k}overlay.js" defer></script><script src="{k}components.js" defer></script></head>', 1)
    s = s.replace('</head>', '<link rel="stylesheet" href="../skills/draft-4619/draft.css"><script src="../skills/draft-4619/draft.js" defer></script></head>', 1)
    (H / out).write_text(s)
page("home/home.html", "home.html")
page("ticket/ticket-working.html", "ticket.html", [("Plan the autumn newsletter", "Order the food for the team lunch"), ("Newsletter preview", "Shopping list"),
    ("Collected the three stories and wrote the intro.", "Wrote the shopping list for 12 people."), ("Sending a test mail to the team list…", "Looking up prices in Migros Online…"),
    ("Test mail queued for 4 people", "Waiting for you to sign in"), ("Send a test mail to the team", "Fill the basket"), ("A draft is ready to send on Tuesday", "The basket is ready to order")])
page("chat/chat-ask-owner.html", "chat.html")
page("skills/skills.html", "skills.html", [('data-prefix="demo"', 'data-prefix="draft-4619/demo"')])
d = json.loads((M / "skills/demo/api/page").read_text())
sv = [s for s in d["services"] if s["server"] in ("crm", "playwright", "linear", "github")]
for s in sv:
    if s["server"] == "crm":
        s.update(problems=["Not signed in yet"], signin="Not signed in yet", looks=[{"say": "Not signed in yet.", "fix": "", "detail": ""}])
migros = json.loads(json.dumps(next(s for s in sv if s["server"] == "crm")))
migros.update(id="service:workspace:migros", name="Migros Online", server="migros", where="workspace", description="Web service at mcp.migros.example",
    problems=["The sign-in ran out"], signin="The sign-in ran out", looks=[{"say": "You need to sign in again. A helper waits for it.", "fix": "", "detail": ""}])
notion = json.loads(json.dumps(migros))
notion.update(id="service:workspace:notion", name="Notion", server="notion", description="Web service at mcp.notion.example", problems=[], looks=[],
    signin_state="connected", signin="Signed in as severin@example.ch")
d["services"] = [migros, notion, *sv]
(H / "demo/api/page").write_text(json.dumps(d))
