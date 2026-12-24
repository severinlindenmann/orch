// A window between phone and desktop (a tablet, half a screen; ORCH-5421): the menu stays beside the page, so the page
// itself is only about 540 px wide. Every page fits there: nothing scrolls sideways and no name is squeezed to a
// column of a few letters (Webhooks, Calendar, a Space and its Review tab, Settings). On the phone the Space Review tab
// fits too and Quiet hours shows its value. An add-on tile reached with Tab shows a ring.
const NAME = 'Summer camp for the children of Zürich and Winterthur with a long name';

// Runs in the page: how far it scrolls sideways, and every text column narrower than its words need.
function squeezed(rules) {
  const out = [], vw = window.innerWidth;
  const wide = document.documentElement.scrollWidth - vw;
  if (wide > 1) out.push(`scrolls sideways (${wide} px too wide)`);
  for (const [sel, min] of rules) {
    const els = [...document.querySelectorAll('main ' + sel)].filter(e => e.getClientRects().length);
    if (!els.length) out.push(`${sel} is not on the page`);
    for (const e of els) {
      const r = e.getBoundingClientRect();
      if (r.width < min || r.right > vw + 1) out.push(`${sel} is ${Math.round(r.width)} px wide (wants ${min}), ends at ${Math.round(r.right)}: ${e.innerText.trim().slice(0, 40)}`);
    }
  }
  return [...new Set(out)];
}

module.exports = {
  name: 'Middle width (768 px): Webhooks, Calendar, Space and Settings are readable; Space Review and Quiet hours fit the phone',
  covers: ['page:webhooks', 'page:space', 'page:settings/inbox', 'page:settings/rules', 'page:settings/notify', 'page:addons'],
  async run({ page, open, reload, must, orch, orchAsPerson, python, standins, workspace, until, shot }) {
    const fs = require('node:fs'), path = require('node:path'), r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    const sid = JSON.parse(orch('space', 'new', NAME, '--icon', '🏕', '--json')).space.id;
    const today = new Date().toISOString().slice(0, 10);
    const tid = JSON.parse(orch('ticket', 'new', 'Answer the contact requests of every customer in the region', '--space', sid, '--due', today, '--json')).id;
    const hook = JSON.parse(orchAsPerson('relay', 'webhook', 'new', '--permanent', '--ticket', tid, '--json'));
    python(['import sys', 'from pathlib import Path', 'from orch import webhooklog',
      'webhooklog.note(Path(sys.argv[1]), {"id": "m_mid000000000", "type": "webhook", "from": "webhook:" + sys.argv[2], "body": {"payload": "Name: Customer"}})'].join('\n'), workspace, hook.id);
    orchAsPerson('addon', 'add', 'insights', '--project-only');  // an add-on with a page has a tile that is a link
    await open('#home');
    await until(s => (s.spaces || []).some(x => x.id === sid), 'the Space');
    await open('#webhooks');
    await reload();  // the page was drawn before the relay and the webhook existed

    const problems = [];
    const look = async (width, hash, ready, rules, name) => {
      await page.setViewportSize({ width, height: width > 500 ? 1024 : 844 });
      await open(hash);
      await page.locator(ready).first().waitFor({ timeout: 30000 });
      await page.waitForTimeout(300);
      for (const p of await page.evaluate(squeezed, rules)) problems.push(`${width} ${hash}: ${p}`);
      if (name) await shot(name + '-' + width);
    };
    await look(768, '#webhooks', '.wh-item', [['.wh-tog-t', 200], ['.wh-goes', 200], ['.wh-list .rlog-what', 80]], 'webhooks');
    await look(768, '#tickets?layout=calendar', '.cal-grid', [['.cal-row>.cal-cell', 60]], 'calendar');
    await look(768, '#space/' + sid, '.space-head', [['.space-head-main', 240]], 'space');
    await look(768, '#space/' + sid + '/review', '.space-fold', [['.space-fold .space-tabs', 200]], 'space-review');
    await look(768, '#settings/inbox', '.source-row', [['.source-name', 200]], 'settings-inbox');
    await look(768, '#settings/rules', '.may-row', [['.may-name', 160]], 'settings-rules');
    await look(390, '#space/' + sid + '/review', '.space-fold', [['.space-fold .space-tabs', 200]], 'space-review');
    await look(390, '#settings/notify', '[data-quiet=from]', [['.ui-select:has([data-quiet=from])', 72]], 'quiet-hours');

    await page.setViewportSize({ width: 768, height: 1024 });
    await open('#addons');
    await until(s => (s.addons || []).some(a => a.name === 'insights' && a.active), 'Insights turned on');
    const tile = page.locator('main a.addon-tile').first();
    await tile.waitFor({ timeout: 15000 }).catch(() => problems.push('768 #addons: no add-on tile to press'));
    must(await tile.count(), 'the page is squeezed:\n' + problems.join('\n'));
    await tile.focus();
    await page.keyboard.press('Tab');
    await page.keyboard.press('Shift+Tab');
    const ring = await tile.evaluate(e => { const s = getComputedStyle(e); return e === document.activeElement ? s.outlineStyle + ' ' + s.outlineWidth : 'not focused'; });
    if (ring !== 'solid 2px') problems.push('768 #addons: the tile the keyboard is on has no ring (' + ring + ')');
    must(!problems.length, 'the page is squeezed:\n' + problems.join('\n'));
  },
};
