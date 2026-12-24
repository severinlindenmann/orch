// A tablet or half a window (ORCH-5421): at 768 px the menu stays beside the page, so the page has about 540 px while
// the pages still used their wide columns: one letter per line on Webhooks and Settings > Inbox, day columns of 15 px
// on the calendar, a Space's Review tab wider than the window. Here every such page is opened at 768 px (and just over
// the 900 px step) and at 390 px with long names: nothing scrolls sideways, no short word is broken over two lines, the
// times on Pulse stand apart, Quiet hours shows its value, and an add-on tile reached with Tab has a ring.
const fs = require('node:fs');
const path = require('node:path');
const LONG = 'Summer camp 2027 with a rather long name for Zürich and Winterthur';
const idOf = out => (/\[(t_[A-Za-z0-9]+)\]/.exec(out) || [])[1];
const day = n => { const d = new Date(); d.setDate(d.getDate() + n); return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-'); };

// two steps of a helper on one ticket, so Pulse draws its lines and times
const STEPS = String.raw`
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from orch import adapters, hider, tickets
from orch.record import RecordWriter
root, tid = Path.cwd(), sys.argv[1]
tool = next(iter(adapters._registry()))
tickets.set_status(root, tid, "active", "agent:" + tool)
w = RecordWriter(root, hider=hider.Hider({"demo-key": "MIDDLE-demo-key-0001"}))
for n, m in ((1, 20), (2, 2)):
    at = (datetime.now(UTC) - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
    w.append({"v": 1, "seq": n, "run": "r_middle01", "session": "5a2f9c1e-77aa-4b2e-9d10-1c2b3a4d5e70", "agent": "main", "parent": None,
              "at": at, "ticket": tid, "harness": tool, "coverage": "full", "id": "toolu_middle%03d" % n, "via": "hook", "kind": "step", "text": "Read",
              "used": {"kind": "tool", "name": "Read", "action": None, "source": "builtin", "version": None}, "outcome": None, "detail": None})
`;

module.exports = {
  name: 'Middle width: at 768 px and 390 px no page is squeezed to letters or scrolls sideways',
  covers: ['page:webhooks', 'page:tickets', 'page:space', 'page:pulse', 'page:addons', 'page:settings/inbox', 'page:settings/notify'],
  async run({ page, open, must, orch, orchAsPerson, python, addonOn, addonOff, workspace, standins, until, shot }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    const sid = JSON.parse(orch('space', 'new', LONG, '--icon', '🏕️', '--json')).space.id;
    const tid = JSON.parse(orch('ticket', 'new', 'Answer the contact requests for the ' + LONG, '--space', sid, '--json')).id;
    orch('ask', tid, 'Which campsite do I book now?', '--option', 'The lake', '--option', 'The forest');
    const due = idOf(orch('ticket', 'new', 'Order the tents for the ' + LONG, '--due', day(0)));
    orch('ticket', 'new', 'Send the invoice for the ' + LONG, '--due', day(-2));
    python(STEPS, due);
    for (const name of ['automation', 'focus']) addonOn(name);  // a tile with a page; Pulse shows while Focus is on
    orchAsPerson('relay', 'webhook', 'new', '--permanent', '--ticket', tid, '--json');
    await open('#home');
    await until(s => (s.addons || []).some(a => a.dashboard?.panel === 'phone') && (s.addons || []).some(a => a.name === 'automation') && (s.addons || []).some(a => a.name === 'focus') && (s.spaces || []).some(x => x.id === sid)
      && JSON.stringify(s.tickets || []).includes(due), 'the relay, the Space and its tickets');

    // a short word drawn on more than one line (its letters have different tops), and how far the page scrolls sideways
    const look = () => page.evaluate(() => {
      const broken = [], main = document.querySelector('main'), range = document.createRange();
      const walk = document.createTreeWalker(main, NodeFilter.SHOW_TEXT);
      for (let n = walk.nextNode(); n; n = walk.nextNode()) {
        const el = n.parentElement;
        if (!el || !el.checkVisibility() || el.closest('svg,script,style,textarea,option,.sr-only')) continue;
        for (const m of n.data.matchAll(/[\p{L}\p{N}]{2,14}/gu)) {
          range.setStart(n, m.index); range.setEnd(n, m.index + m[0].length);
          const tops = [...range.getClientRects()].filter(b => b.width > 0).map(b => b.top);
          if (tops.length > 1 && Math.max(...tops) - Math.min(...tops) > 6) broken.push(m[0]);
        }
      }
      return { broken: [...new Set(broken)].slice(0, 12), sideways: document.documentElement.scrollWidth - document.documentElement.clientWidth };
    });
    const was = page.viewportSize(), bad = [];
    const pages = [['#webhooks', '[data-wh-page] .wh-head', 'webhooks'], ['#tickets?layout=calendar', '.cal-page', 'calendar'],
      ['#tickets?layout=calendar&cal=week', '.cal-page', 'calendar-week'], ['#space/' + sid, '[data-key="space-head"]', 'space'],
      ['#space/' + sid + '/review', '[data-key="space-fold"]', 'space-review'], ['#pulse', '.pulse-ax', 'pulse'],
      ['#settings/inbox', '.source-row', 'settings-inbox'], ['#settings/limits', '.settings-content', 'settings-limits'], ['#settings/rules', '.may-row', 'settings-rules'],
      ['#settings/general', '[data-key="settings-folder-name"]', 'settings-general'], ['#settings/notify', '[data-key="set-quiet-from"]', 'settings-notify'], ['#settings/contacts', '[data-key="settings-phone"]', 'settings-relay']];
    for (const width of [768, 920, 390]) {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1024 });
      for (const [hash, part, name] of pages) {
        if (width === 920 && !/webhooks|calendar$|space|pulse|inbox|rules/.test(name)) continue;  // over the step: the pages with columns of their own
        await open(hash);
        const there = await page.locator(part).first().waitFor({ state: 'attached', timeout: 15000 }).then(() => true, () => false);
        if (!there) { bad.push(`${width} ${name}: ${part} did not show`); continue; }
        const seen = await look();
        if (seen.broken.length) bad.push(`${width} ${name}: words broken over two lines: ${seen.broken.join(', ')}`);
        if (seen.sideways > 1) bad.push(`${width} ${name}: the page scrolls ${seen.sideways} px sideways`);
        if (name === 'pulse') {
          const over = await page.locator('.pulse-tick').evaluateAll(ts => { const b = ts.map(t => t.getBoundingClientRect()).filter(x => x.width); return b.some((x, i) => i && x.left < b[i - 1].right + 2); });
          if (over) bad.push(`${width} pulse: the times over the lines overlap`);
        }
        if (name === 'settings-notify') {
          const cut = await page.locator('[data-key="set-row-notify.quiet"]').evaluate(row => {
            const t = row.querySelector('.ui-select-trigger') || row.querySelector('select'), word = t.querySelector('span') || t;
            const r = document.createRange(); r.selectNodeContents(word);
            return { trigger: Math.round(t.getBoundingClientRect().width), room: Math.round(word.getBoundingClientRect().width), word: Math.round(r.getBoundingClientRect().width), text: word.textContent };
          });
          if (cut.room < 8 || cut.word > cut.room + 1) bad.push(`${width} settings-notify: Quiet hours does not show its value ${JSON.stringify(cut)}`);
        }
        await shot(name, null, [[width, width === 390 ? 844 : 1024]]);
      }
    }

    // the keyboard: a tile on All add-ons reached with Tab shows a ring
    await page.setViewportSize({ width: 768, height: 1024 });
    await open('#addons');
    const tile = page.locator('a.addon-tile').first();
    await tile.waitFor({ timeout: 15000 }).catch(() => bad.push('no add-on tile on All add-ons'));
    if (await tile.count()) await tile.focus();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    const ring = await page.evaluate(() => { const a = document.activeElement, s = getComputedStyle(a); return { tile: a.matches('a.addon-tile'), outline: s.outlineStyle + ' ' + s.outlineWidth, shadow: s.boxShadow }; });
    if (!ring.tile || (ring.shadow === 'none' && /^none|^auto| 0px/.test(ring.outline))) bad.push('an add-on tile reached with Tab shows no ring ' + JSON.stringify(ring));
    await shot('addons-focus', null, [[768, 1024]]);
    for (const name of ['automation', 'focus']) await addonOff(name);
    await page.setViewportSize(was);
    must(!bad.length, bad.length + ' squeezed:\n' + bad.join('\n'));
  },
};
