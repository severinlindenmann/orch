// ORCH-6733: an action by keyboard draws its list again, and the keyboard was on nothing: the next Tab started at the top.
// A list that closes by scrolling, Copy with the clipboard refused, Add place, Delete and Undo of a lesson and of a skill,
// Test it and Dismiss of a health check: after each the keyboard is on the button, the next row or the row that came back.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'By keyboard: scrolling, Copy, Add place, Delete, Undo, Test it and Dismiss keep the focus',
  covers: ['page:settings/limits', 'addon.act'],
  async run({ page, open, reload, act, must, until, workspace, orch, orchAsPerson, python, addonOn, addonOff, slowOk, shot }) {
    const on = [], problems = [];
    const frame = page.frameLocator('iframe.embed');
    // where the keyboard is, in the page or in the add-on's frame
    const READ = () => { const a = document.activeElement; return !a || a === document.body ? 'nothing' : `${a.tagName} ${a.getAttribute('aria-label') || a.textContent.trim().slice(0, 60)} | ${(a.closest('li,tr,.card-row,.sw-row') || a).textContent.replace(/\s+/g, ' ').slice(0, 120)}`; };
    const at = () => page.evaluate(READ), inFrame = () => frame.locator('body').evaluate(READ);
    const expect = async (what, read, want) => {
      let got = '';
      for (let i = 0; i < 12; i++) { got = await read(); if (want.test(got)) return; await page.waitForTimeout(250); }
      problems.push(`${what}: the keyboard is on ${got}`);
    };
    const turnOn = async n => { await addonOn(n); on.push(n); slowOk(new RegExp('/addon/' + n + '/')); await until(s => (s.addons || []).some(a => a.name === n), n + ' on'); };
    const press = async el => { await el.focus({ timeout: 15000 }); await page.keyboard.press('Enter'); };
    try {
      // 1. an open list, then the wheel
      await open('#settings/limits');
      const list = page.locator('main .ui-select-trigger:not([disabled])').first();
      await list.waitFor({ timeout: 30000 });
      await list.evaluate(b => { document.body.style.minHeight = '3000px'; b.scrollIntoView({ block: 'center' }); });
      await page.waitForTimeout(300);
      await press(list);
      await page.locator('.ui-option:visible').first().waitFor();
      await page.mouse.move(700, 500);
      await page.mouse.wheel(0, 200);
      await page.waitForFunction(() => !document.querySelector('.ui-select-trigger[aria-expanded=true]'));
      if (!(await list.evaluate(b => b === document.activeElement))) problems.push('scrolling under an open list: the keyboard is on ' + await at());
      await page.evaluate(() => { document.body.style.minHeight = ''; });

      // 2. Copy where the browser refuses the clipboard
      await open('#settings/general');
      await page.evaluate(() => Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: () => Promise.reject(new Error('refused')) } }));
      await press(page.locator('main [data-copy-text]').first());
      await page.locator('.ui-toast').first().waitFor();
      await expect('Copy path', at, /^BUTTON Copy/);

      // 3. Add place
      await open('#home');
      await press(page.getByTestId('ws-switch'));
      await press(page.getByTestId('ws-add'));
      await page.getByLabel('Address').fill('https://eins.example.com');
      await page.keyboard.press('Enter');
      await expect('Add place', at, /eins/i);
      await page.keyboard.press('Escape');

      // and in the one list a person signed in through the relay gets
      await page.route('**/api/places', route => route.fulfill({ json: { relay: [{ id: 'ws_lab', name: 'Lab', icon: null, color: null, current: false, dashboard_url: 'https://lab.example.org', online: true, last_seen: null, web_app: false, hidden: false }],
        relay_name: 'relay.example.org', relay_url: 'https://relay.example.org', computer: 'mac-studio' } }));
      await reload();
      await press(page.getByTestId('ws-switch'));
      await page.getByTestId('ws-menu').getByText('Lab', { exact: true }).waitFor();
      await press(page.getByTestId('ws-add').first());
      await page.getByLabel('Address').fill('https://zwei.example.com');
      await page.keyboard.press('Enter');
      await expect('Add place beside the relay', at, /More for zwei/i);
      await page.keyboard.press('Escape');
      await page.unroute('**/api/places');

      // 4. a lesson
      await turnOn('lessons');
      for (const w of ['Water the plants on Fridays', 'Lock the side door', 'Feed the shop cat']) orchAsPerson('lessons', 'add', w);
      await open('#addon/lessons');
      await reload();
      const lesson = w => page.locator('#addon-blocks li', { hasText: w });
      await lesson('Lock the side door').waitFor({ timeout: 20000 });
      const order = (await page.locator('#addon-blocks li').allInnerTexts()).map(t => t.split('\n')[0]), i = order.findIndex(t => /side door/.test(t));
      await act('addon.act', () => press(lesson('Lock the side door').getByRole('button', { name: 'Delete' })));
      await page.locator('.ui-toast', { hasText: 'Lesson deleted' }).waitFor({ timeout: 15000 });
      await expect('Delete a lesson', at, new RegExp(order[i + 1] || order[i - 1]));
      await shot('lesson-deleted', null, [[1280, 800], [390, 844]]);
      await act('addon.act', () => press(page.locator('.ui-toast').getByRole('button', { name: 'Undo' })));
      await expect('Undo a deleted lesson', at, /Lock the side door/);

      // 5. a skill, and a service that waits for the OK
      for (const n of ['aa-seat-list', 'ab-menu-card']) {
        const dir = path.join(workspace, '.agents', 'skills', n);
        fs.mkdirSync(dir, { recursive: true });
        fs.writeFileSync(path.join(dir, 'SKILL.md'), `---\nname: ${n}\ndescription: Makes the ${n} for a team lunch.\n---\n1. Ask for the names.\n`);
      }
      orch('mcp', 'add', 'offen', '--url', 'https://mcp.example.com/preise');
      python(`import sys
from pathlib import Path
from orch_skills import checkup_core as c
root = Path(sys.argv[1])
version = c.skill_version(c.skill_files(c.skills_dir(root) / "aa-seat-list"))
for n, title in (("a", "Seat list: ask for the day"), ("b", "Menu card: name the price")):
    change = {"files": [{"path": "SKILL.md", "after": "Ask for the day."}]}
    c.save(root, {"schema": c.SCHEMA, "id": "pr_walk6733" + n, "created_at": "2026-12-21T08:12:00Z",
      "checkup": {"ticket": "t_walk6733", "run": "r_walk6733"}, "kind": "skill.fix", "title": title,
      "plain": "Adds a step.", "likely": False, "evidence": [],
      "target": {"kind": "skill", "name": "aa-seat-list", "source": "workspace", "version": version}, "change": change,
      "change_sha256": c.change_sha256(change), "status": "proposed", "decided": None, "applied": None,
      "tests": {"state": "not_run", "cases": [], "ran_at": None, "hash": None}})`, workspace);
      await turnOn('skills');
      await open('#addon/skills');
      const start = page.locator('[data-key="page-start"]');
      await start.waitFor({ timeout: 60000 });
      await act('addon.start', () => start.click());
      await until(s => (s.services || []).some(x => x.addon === 'skills' && x.running === true), 'skills running');
      await reload();
      const fix = t => frame.locator('.card-row', { hasText: t });
      await fix('Seat list: ask').waitFor({ timeout: 60000 });
      await act('addon.act', () => press(fix('Seat list: ask').getByRole('button', { name: 'Test it' })));
      await expect('Test it', inFrame, /^BUTTON (Test again|Accept|Test it|Dismiss) .*Seat list: ask/);
      await act('addon.act', () => press(fix('Seat list: ask').getByRole('button', { name: 'Dismiss' })));
      await expect('Dismiss', inFrame, /^BUTTON .*Menu card: name/);
      const skill = frame.locator('tr[aria-label="Aa seat list"]');
      await press(skill);
      await act('addon.act', () => press(frame.locator('dialog[open]').getByRole('button', { name: 'Delete', exact: true })));
      await frame.locator('.ui-toast', { hasText: 'Moved to the Bin' }).waitFor({ timeout: 20000 });
      await expect('Delete a skill', inFrame, /^TR /);
      await act('addon.act', () => press(frame.locator('.ui-toast').getByRole('button', { name: 'Undo' })));
      await expect('Undo a deleted skill', inFrame, /^TR Aa seat list/);
      await frame.getByRole('tab', { name: /services/i }).click();
      await frame.locator('tr', { hasText: 'Offen' }).first().click();
      const panel = frame.locator('dialog[open]');
      await panel.getByText('Helpers get it after your OK.').first().waitFor();
      if (/Sees it|Helpers get it in/.test(await panel.innerText())) problems.push('a service that waits for the OK names a helper that sees it: ' + await panel.innerText());
      await shot('waits', null, [[1280, 800], [390, 844]]);
    } catch (e) {
      problems.push(`then it stopped: ${String(e?.message || e).split('\n')[0]}`);   // what was wrong before says why
    } finally {
      await open('#home').catch(() => {});
      for (const n of on) await addonOff(n).catch(() => {});
    }
    must(!problems.length, 'the keyboard place is lost:\n' + problems.join('\n'));
  },
};
