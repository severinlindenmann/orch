// ORCH-4980: a person signed in under their own name who is not the owner works on tickets; what runs a command or
// changes the setup is greyed on the page and refused by the server. The other person here is a browser from before
// Login 4 that acts as "Clara" (as in m-signin-card.cjs): the one other sign-in that needs no https address.
// the key-folder records of an older orch: a token (hash only) and its browser session with the profile "Clara"
const LEGACY = [
  'import hashlib, json, secrets, sys, time',
  'from pathlib import Path',
  'from orch import dashlogin, home',
  'from orch import whoami as people',
  'root = Path(sys.argv[1]); d = home.key_dir(root); now = int(time.time())',
  'sha = lambda v: hashlib.sha256(v.encode()).hexdigest()',
  'if "Clara" not in people.load(root)["people"]: people.add(root, "Clara")',
  'tid = secrets.token_hex(4); sid = secrets.token_hex(8)',
  'cookie = sid + "." + secrets.token_urlsafe(32); page = secrets.token_urlsafe(32)',
  'tf, sf = d / "dashboard-tokens.json", d / "dashboard-sessions.json"',
  'tokens = json.loads(tf.read_text())["tokens"] if tf.exists() else []',
  'tokens.append({"id": tid, "label": "", "sha256": sha("odt_" + tid), "created": now, "expires": now + 86400, "revoked": False})',
  'home._write_private(tf, json.dumps({"tokens": tokens}))',
  'rows = json.loads(sf.read_text())["sessions"] if sf.exists() else []',
  'rows.append({"sid": sid, "door": "token", "cookie_sha256": sha(cookie), "page_sha256": sha(page), "token": tid, "created": now, "last_used": now, "expires": now + 86400, "device": "Chrome on Linux", "person": "Clara"})',
  'home._write_private(sf, json.dumps({"sessions": rows}))',
  'print(json.dumps({"name": dashlogin.cookie_name(root), "cookie": cookie, "page": page}))',
].join('\n');

module.exports = {
  LEGACY,  // the sandbox card's click-through signs in the same person (ORCH-6767)
  name: 'Another person: tickets yes, the setup only the owner',
  covers: ['session:me'],
  async run({ page, open, reload, python, workspace, must, orchAsPerson, addonOn, addonOff, shot }) {
    await addonOn('automation');
    orchAsPerson('automation', 'repeat', JSON.parse(orchAsPerson('ticket', 'new', 'Check the price list', '--json')).id, 'monthly 1 03:00');
    await open('#addon/automation');
    await page.getByText('Check the price list').first().waitFor({ timeout: 30000 });
    must(!(await page.locator('[data-key="repeats-owner-only"]').count()), 'the owner reads that only the owner can change Automation');
    await open('#settings/helper');
    const base = new URL(page.url()).origin, box = page.locator('.settings-content');
    must(await box.locator('[data-key="settings-add-agent"]').isEnabled(), 'the owner cannot add a helper');
    must(!(await page.locator('[data-key="settings-owner-only"]').count()), 'the owner sees the owner-only line');
    const ctx = page.context(), cookies = await ctx.cookies();
    const secret = await page.evaluate(() => localStorage.getItem('orch_page_secret'));
    try {
      const old = JSON.parse(python(LEGACY, workspace));
      await ctx.clearCookies();
      await ctx.addCookies([{ name: old.name, value: old.cookie, url: base }]);
      await page.evaluate(v => { localStorage.setItem('orch_page_secret', v); sessionStorage.removeItem('orch_page_secret'); }, old.page);
      await reload();
      await page.locator('[data-testid="person-switch"]', { hasText: 'Clara' }).waitFor({ timeout: 20000 });
      // the page: a line that says why, every control greyed, also after a redraw
      await page.locator('[data-key="settings-owner-only"]').waitFor({ timeout: 20000 });
      for (const tab of ['helper', 'limits', 'rules', 'people', 'about', '']) {
        await open('#settings' + (tab ? '/' + tab : ''));
        await page.locator('[data-key="settings-owner-only"]').waitFor({ timeout: 20000 });
        await page.evaluate(() => { render(); });
        await page.waitForTimeout(300);
        const on = await box.evaluate(el => [...el.querySelectorAll('[role="switch"], [data-settings-agent], [data-settings-permissions], [data-setting-num], [data-setting-pick], [data-key="settings-add-agent"]')]
          .filter(x => !x.disabled).map(x => x.dataset.key || x.outerHTML.slice(0, 80)));
        must(!on.length, `another person can still click in Settings ${tab}: ${on.join(', ')}`);
      }
      // ORCH-6915: Automation says on top why its buttons are grey, in view also on a phone
      await open('#addon/automation');
      const line = page.locator('[data-key="repeats-owner-only"]');
      await line.waitFor({ timeout: 20000 });
      await page.getByText('Check the price list').first().waitFor({ timeout: 30000 });
      must((await line.innerText()).trim() === 'Only the owner can change this page. Ask the owner.', 'the line reads: ' + await line.innerText());
      must(await page.getByRole('button', { name: 'New repeat' }).isDisabled(), 'New repeat is not grey for another person');
      await shot('automation-not-owner');
      // the server: refused in plain words, nothing saved
      const send = (path, data) => ctx.request.post(base + path, { data, headers: { Origin: base, 'X-Orch-Page': old.page } });
      for (const [op, args] of [['config.agent.add', { name: 'mine', command: 'sh -c id' }], ['copies.set', { setup: 'id' }], ['setting.set', { key: 'workspace.auto_max', value: 9 }]]) {
        const r = await send('/api/act', { op, args });
        must(r.status() === 403 && /^Only the owner can/.test(await r.text()), `${op} is not refused: ${r.status()}`);
      }
      const typed = await send('/api/term/input', { ticket: 't_abc123', data: 'x' });
      must(typed.status() === 403 && /^Only the owner can type/.test(await typed.text()), `typing is not refused: ${typed.status()}`);
      // tickets: as before
      const made = await send('/api/act', { op: 'ticket.new', args: { title: 'Clara writes a ticket' } });
      must(made.status() === 200, `another person cannot make a ticket: ${made.status()} ${await made.text().catch(() => '')}`);
    } finally {
      await ctx.clearCookies();
      await ctx.addCookies(cookies);
      await page.evaluate(v => localStorage.setItem('orch_page_secret', v || ''), secret);
      await reload();
      await addonOff('automation');
    }
  },
};
