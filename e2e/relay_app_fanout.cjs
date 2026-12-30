// MSG-I / MSG-J browser half (ORCH-2835, message-standard.md §12): the relay browser app /app like a person uses it.
// usage: PW_DIR=<node_modules holding playwright> node relay_app_fanout.cjs <mode> <relay url> <person file> <ctl dir> <shots dir|""> ...
//   the person file (WebPerson in scenarios_fanout.py): name, password, authenticator secret (hex), last used step,
//   recovery codes. The browser signs in at /app with that relay account (ORCH-4140: no invitation links any more).
//   see   <ticket title> <question words> <option>   sign in, open the ticket by a click, the question card shows
//   allow <command title> <command id>               sign in, wait for ctl/click, Allow once on the command card,
//                                                    then wait for ctl/confirm and for the label without "· sent"
//   group <ticket title> <words to the person> <a member's file> <my words> <my file>   open the group under Chats, read both,
//                                                    write back with a file; it stands there once
// Prints one JSON line per step ({step, ...}); a failed step prints {fail} and exits 1.
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { chromium } = require(path.join(process.env.PW_DIR, 'playwright'));
const headless = require('./headless.cjs'); // the keychain options (ORCH-615)
const [mode, relay, credFile, ctl, shots, ...rest] = process.argv.slice(2);
const person = JSON.parse(fs.readFileSync(credFile, 'utf8'));
const WIDTHS = [[1280, 800], [1920, 1080], [390, 844]];
const say = (o) => console.log(JSON.stringify(o));

// the authenticator's code of a step not used yet, else a recovery code (as relay/tests/browser-page/signin.mjs)
function totp(step) {
  const msg = Buffer.alloc(8); msg.writeBigUInt64BE(BigInt(step));
  const h = crypto.createHmac('sha1', Buffer.from(person.secret, 'hex')).update(msg).digest();
  const o = h[h.length - 1] & 15;
  return String((((h[o] & 127) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3]) % 1e6).padStart(6, '0');
}
function nextCode() {
  const step = Math.floor(Date.now() / 1000 / 30);
  if (step > person.used) { person.used = step; return totp(step); }
  return person.recovery.shift();
}

async function waitFile(name, ms) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (fs.existsSync(path.join(ctl, name))) return;
    await new Promise((ok) => setTimeout(ok, 200));
  }
  throw new Error('no go for ' + name);
}

(async () => {
  const b = await headless.launch(chromium);
  const errors = [];
  let p;
  try {
    p = await (await b.newContext({ viewport: { width: 1280, height: 800 } })).newPage();
    p.on('pageerror', (e) => errors.push(String(e)));
    const pictures = async (name) => {
      if (!shots) return;
      for (const [w, h] of WIDTHS) {
        await p.setViewportSize({ width: w, height: h });
        await p.waitForTimeout(300);
        await p.screenshot({ path: path.join(shots, `${name}-${w}.png`), fullPage: true });
      }
      await p.setViewportSize({ width: 1280, height: 800 });
    };
    // a tab of the list: the filter above it on a computer, the bottom bar on a phone
    const tab = (k) => p.locator(`.x-filter [data-tab=${k}]:visible, #tabbar [data-tab=${k}]:visible`).first().click();
    // sign in with the relay account: /app, the relay's own sign-in pages (name, password, code), back to /app
    await p.goto(relay + '/app');
    await p.getByRole('heading', { name: 'Sign in' }).waitFor({ timeout: 30000 });
    await p.getByRole('button', { name: 'Sign in' }).click();
    await p.waitForURL(/\/signin\/sf_/, { timeout: 30000 });
    await p.getByLabel('Name').fill(person.name);
    await p.getByLabel('Password').fill(person.password);
    await p.getByRole('button', { name: 'Sign in' }).click();
    await p.getByLabel('Code from your authenticator app').fill(nextCode());
    await p.getByRole('button', { name: 'Sign in' }).click();
    await p.waitForURL(relay + '/app', { timeout: 30000 });
    // ORCH-4141 (draft A): each workspace is a chat row under Chats, tickets are under the Tickets tab
    await p.locator('.x-chat').first().waitFor({ timeout: 30000 });
    await p.locator('#b-conn[data-conn=live]').waitFor({ timeout: 30000 });
    say({ step: 'signed_in' });

    if (mode === 'see') {
      const [title, words, option] = rest;
      await waitFile('look', 180000);
      await tab('tickets');
      await p.locator('[data-open-ticket]', { hasText: title }).first().click({ timeout: 30000 });
      const card = p.locator('.qcard', { hasText: words });
      await card.waitFor({ timeout: 20000 });
      await card.getByRole('button', { name: option }).waitFor();
      const item = await card.getAttribute('data-item');
      await pictures('msg-i-browser');
      say({ step: 'seen', item });
    } else if (mode === 'allow') {
      const [, id] = rest;
      await waitFile('click', 120000);
      const card = p.locator(`.qcard[data-item="${id}"]`);
      // the card is in the conversation of the workspace it is for (no ticket yet): open it if it is not shown
      // (each workspace's own chat is a row under Chats: try them in turn)
      await tab('chats');
      for (let i = 0; i < 30 && !(await card.count()); i++) {
        const rows = p.locator('.x-chat');
        const n = await rows.count();
        if (n) await rows.nth(i % n).click().catch(() => {});
        await p.waitForTimeout(1000);
      }
      await card.getByRole('button', { name: 'Allow once' }).click({ timeout: 20000 });
      // allowing a command needs a fresh code; the sign-in's code counts for 10 minutes, else the app asks for one
      const stepup = p.locator('#stepup');
      const settledOrAsked = await Promise.race([
        card.locator('[data-settled=allowed]').waitFor({ timeout: 20000 }).then(() => 'settled'),
        p.getByRole('heading', { name: 'Type a fresh code' }).waitFor({ timeout: 20000 }).then(() => 'asked'),
      ]);
      if (settledOrAsked === 'asked') {
        await stepup.getByLabel('Code').fill(nextCode());
        await stepup.getByRole('button', { name: 'Confirm' }).click();
      }
      await card.locator('[data-settled=allowed]').waitFor({ timeout: 20000 });
      say({ step: 'clicked', label: (await card.locator('[data-settled]').innerText()).trim() });
      await pictures('msg-j-browser-relay');
      await waitFile('confirm', 180000);
      const settled = card.locator('[data-settled]');
      let label = '';
      for (let i = 0; i < 90; i++) {
        label = (await settled.innerText().catch(() => '')).trim();
        if (label && !label.includes('· sent')) break;
        await p.waitForTimeout(1000);
      }
      await pictures('msg-j-browser-owner');
      say({ step: 'confirmed', label });
    } else if (mode === 'group') {
      // a group's own room (ORCH-6736): what the members wrote and shared, then a text and a file from here
      const [title, words, file, mine, pick] = rest;
      await waitFile('look', 180000);
      await tab('chats');
      await p.locator('[data-open-group]', { hasText: title }).first().click({ timeout: 20000 });
      const room = p.locator('[role=log][aria-label^="Group "]'), line = (t) => room.locator('.msg-row', { hasText: t });
      await line(words).waitFor({ timeout: 20000 });
      await line(file).locator('[data-download]').waitFor({ timeout: 20000 });
      const got = p.waitForEvent('download', { timeout: 20000 });
      await line(file).locator('[data-download]').click();
      const down = fs.readFileSync(await (await got).path(), 'utf8');
      await pictures('msg-group-web');
      say({ step: 'read', who: (await line(words).locator('.msg-from').innerText()).trim(), down });
      await p.locator('[data-composer] [name=text]').fill(mine);
      await p.locator('[data-composer] input[type=file]').setInputFiles(pick);
      await p.locator('[data-composer] button[type=submit]').click();
      await line(mine).waitFor({ timeout: 20000 });
      say({ step: 'written' });
      await waitFile('passed', 180000);
      await p.waitForTimeout(3000); // the host's copy of my text is here now: still one bubble
      say({ step: 'once', mine: await line(mine).count(), own: await room.locator('.msg-row.mine').count() });
      await pictures('msg-group-web-mine');
      // the ticket's chat: my text once there too
      await tab('tickets');
      await p.locator('[data-open-ticket]', { hasText: title }).first().click({ timeout: 20000 });
      await p.locator('#b-thread .msg-row', { hasText: mine }).first().waitFor({ timeout: 20000 });
      say({ step: 'ticket', mine: await p.locator('#b-thread .thread-line, #b-thread .sys-line').filter({ hasText: mine }).count() });
      await pictures('msg-group-web-ticket');
    } else {
      throw new Error('unknown mode ' + mode);
    }
    const real = errors.filter((e) => !/Failed to load resource/.test(e));
    if (real.length) throw new Error('script errors: ' + real.join(' | '));
    say({ step: 'done' });
    await b.close();
  } catch (e) {
    if (p && shots) await p.screenshot({ path: path.join(shots, `fail-${mode}.png`) }).catch(() => {});
    say({ fail: String(e && e.message || e).slice(0, 600) });
    await b.close().catch(() => {});
    process.exit(1);
  }
})();
