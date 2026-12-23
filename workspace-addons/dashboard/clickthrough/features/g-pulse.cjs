// Pulse (ORCH-4232, the owner picked C2 on ORCH-3984): every ticket's trace, live, from the workspace stream
// (/api/activity, ORCH-4231). Seeded with this checkout's orch: a ticket a helper works on (steps and files in the
// activity record), one that moved to Review, one with a plain question. The person: finds Pulse right under Live,
// reads the since-you-left line and the question in Needs you, sees one trace per ticket with All helpers first,
// filters to Files, switches to Last 15 min, pauses (a new line waits, "Go on · 1 new"), goes on, opens a ticket's
// lines and closes them with Esc, and unfolds the quiet tickets. Reload: the page is still there and live.
const SEED = String.raw`
import json, sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from orch import adapters, hider, tickets
from orch.record import RecordWriter
root = Path.cwd()
ME = "human:you"
H = next(iter(adapters._registry()))  # a helper tool orch knows (its name lives in the adapter list only)
AGENT = "agent:" + H
def at(m):
    return (datetime.now(UTC) - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
work = tickets.create(root, "Newsletter logo", ME)
tickets.set_status(root, work["id"], "active", AGENT)
w = RecordWriter(root, hider=hider.Hider({"demo-key": "PULSE-demo-key-0001"}))  # the record hides key values; a demo one
n = 0
def step(m, name, files=None):
    global n
    n += 1
    v = {"v": 1, "seq": n, "run": "r_pulse01", "session": "5a2f9c1e-77aa-4b2e-9d10-1c2b3a4d5e6f", "agent": "main", "parent": None,
         "at": at(m), "ticket": work["id"], "harness": H, "coverage": "full", "id": "toolu_pulse%03d" % n, "via": "hook",
         "kind": "step", "text": name, "used": {"kind": "tool", "name": name, "action": None, "source": "builtin", "version": None},
         "outcome": None, "detail": None}
    if files is not None:
        v["files"] = files
    w.append(v)
for m, name, files in [(40, "Read", ["brief.md"]), (39, "Read", None), (38, "Edit", ["logo.svg"]), (25, "Bash", None), (24, "Bash", None),
                       (12, "Edit", ["logo-dark.svg"]), (3, "Read", None), (2, "Bash", None), (1, "Edit", ["logo.svg"])]:
    step(m, name, files)
rev = tickets.create(root, "Opening hours on the website", ME)
tickets.set_status(root, rev["id"], "review", AGENT)
ask = tickets.create(root, "Sign-in page", ME)
tickets.ask(root, ask["id"], "Which login button should stay?", ["Google", "E-mail"], "Google", AGENT)
quiet = tickets.create(root, "Price list for spring", ME)
tickets.check_add(root, quiet["id"], "Collect the prices", AGENT)
print(json.dumps({"work": work["id"], "rev": rev["id"], "ask": ask["id"], "quiet": quiet["id"], "key": work.get("key")}))
`;
module.exports = {
  name: 'Pulse: one trace per ticket, live; Needs you, filter, time range, Pause, a ticket\'s lines, quiet tickets',
  covers: ['page:pulse'],
  async run({ page, open, reload, orch, python, must, shot, until }) {
    orch('addon', 'add', 'focus', '--yes');  // Pulse sits under Live, which shows while Focus is on
    try { await pulseWalk({ page, open, reload, orch, python, must, shot, until }); }
    finally { orch('addon', 'remove', 'focus'); }  // the add-ons start off for the next click-through (q-docs reads Off)
  },
};

async function pulseWalk({ page, open, reload, orch, python, must, shot, until }) {
  {
    const seeded = JSON.parse(python(SEED).trim().split('\n').pop());
    await open('#pulse');
    // seeded outside the page: the page's state takes the question in a moment later
    await until(s => (s.tickets || []).some(t => t.id === seeded.ask && (t.questions || []).length), 'the open question');
    await reload();
    const link = page.locator('.sidebar a[href="#pulse"]');
    await link.waitFor({ timeout: 20000 }).catch(() => {});
    must(await link.count() === 1, 'no Pulse entry in the menu');
    const live = page.locator('.sidebar a[href^="#addon/focus"]');
    if (await live.count()) {
      const [a, b] = [await live.boundingBox(), await link.boundingBox()];
      must(a && b && b.y > a.y && b.y - a.y < 60, 'Pulse is not right under Live in the menu');
    }
    await page.locator('[data-key="pulse-mon"]').waitFor({ timeout: 20000 });
    await page.locator('[data-key="pulse-since"]', { hasText: /(question waits|questions wait) for you/ }).waitFor({ timeout: 20000 }).catch(() => {});
    const since = await page.locator('[data-key="pulse-since"]').innerText();
    must(/^(In the last hour|Since you left)/.test(since) && /(question waits|questions wait) for you/.test(since), 'the since-you-left line does not lead with the open question: ' + since);
    // two rows show first: questions of other click-throughs on this server can stand before ours
    const rest = page.locator('[data-pulse="needs-all"]');
    if (await rest.count()) await rest.click();
    must(/Which login button should stay/.test(await page.locator('[data-key="pulse-needs"]').innerText()), 'the question is not in Needs you');
    const all = page.locator('[data-key="pulse-all"]');
    must(/All helpers/.test(await all.innerText()) && /\b9\b steps/.test(await all.innerText()), 'All helpers does not count the 9 steps: ' + await all.innerText());
    const row = page.locator(`[data-key="pulse-row-${seeded.work}"]`);
    await row.waitFor();
    must(await row.locator('.pulse-svg path').count() === 1 && await row.locator('.pulse-file').count() === 3, 'the working ticket has no trace with 3 file dots');
    must(await page.locator(`[data-key="pulse-row-${seeded.ask}"] .pulse-go`).count() === 1, 'the ticket with the question does not point to Needs you');
    await shot('pulse-1280');

    // ORCH-4755: on a phone every row and its "Needs you" link are 44 px to tap
    await page.setViewportSize({ width: 390, height: 844 });
    const small = await page.$$eval('[data-key="pulse-mon"] button', bs => bs.map(b => [b.innerText.trim().slice(0, 30), b.getBoundingClientRect().height]).filter(([, h]) => h > 0 && h < 43.5));
    must(!small.length, 'Pulse has rows under 44 px on a phone: ' + JSON.stringify(small));
    await shot('pulse-phone', page.locator('[data-key="pulse-fold"], [data-key="pulse-mon"] .pulse-row').last());
    await page.setViewportSize({ width: 1280, height: 800 });

    // filter chips: Files dims the marks that are not files; counts are on the chips
    await page.locator('[data-key="pulse-f-files"]').click();
    must(await page.locator('[data-key="pulse-f-files"]').getAttribute('aria-pressed') === 'true', 'the Files chip does not stay picked');
    await page.locator('[data-key="pulse-f-all"]').click();
    // time choice
    await page.locator('[data-key="pulse-last"] [data-last="15"]').click();
    must(/Last 15 min/.test(await page.locator('[data-key="pulse-head"]').innerText()), 'Last 15 min does not change the traces');
    await page.locator('[data-key="pulse-last"] [data-last="60"]').click();

    // Pause: a new line waits and the button says so; Go on draws it
    await page.locator('[data-key="pulse-pause"]').click();
    orch('check', 'add', seeded.work, 'Send the logo to the printer');
    await page.locator('[data-key="pulse-pause"]', { hasText: /Go on · 1 new/ }).waitFor({ timeout: 20000 });
    await page.locator('[data-key="pulse-pause"]').click();
    must(/Pause/.test(await page.locator('[data-key="pulse-pause"]').innerText()), 'Go on does not end the pause');

    // a ticket's lines: open, read, Esc closes
    await row.locator('.pulse-l').click();
    const lines = page.locator(`[data-key="pulse-lines-${seeded.work}"]`);
    await lines.waitFor();
    must(/worked through|wrote/.test(await lines.innerText()), 'the ticket\'s lines do not fold the helper\'s steps: ' + await lines.innerText());
    must(await lines.locator('a[data-key="pulse-open-ticket"]').count() === 1, 'no Open ticket in the lines');
    await shot('pulse-lines');
    await page.keyboard.press('Escape');
    await lines.waitFor({ state: 'detached' });

    // the quiet tickets are one row that unfolds
    const fold = page.locator('[data-key="pulse-fold"]');
    if (await fold.count()) {
      await fold.click();
      await page.locator(`[data-key="pulse-row-${seeded.quiet}"]`).waitFor();
    }
    await reload();
    await page.locator('[data-key="pulse-mon"]').waitFor({ timeout: 20000 });
    must(!(await page.locator('.page-notice').count()), 'the page says it is not live after a reload');
  }
}
