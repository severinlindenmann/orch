// ORCH-4619: sign in to an MCP server from the Skills page, against the stand-in server of server.py. The browser comes
// back by itself, or (another computer) the person pastes the address of the last page. Nothing is kept before the person
// says whose account it is. Then the sign-in runs out while a helper waits: one Sign in again button on Home and on the
// ticket, and a new sign-in takes both away. The service's sign-in page is played here: it is never a real one.
const fs = require('fs');
const path = require('path');

module.exports = {
  name: 'Skills: sign in to an MCP server, see the account, use it',
  covers: ['page:home', 'mcp.ok', 'mcp.signin.start', 'mcp.signin.status', 'mcp.signin.paste', 'mcp.signin.keep', 'mcp.signin.cancel'],
  async run({ page, open, reload, act, must, orch, python, workspace, until, standins, addonOn, addonOff, shot }) {
    await addonOn('skills');
    orch('mcp', 'add', 'shop', '--url', standins.mcp + '/mcp', '--label', 'Shop');
    let comesBack = true, asked = null;
    await page.context().route(u => u.href.startsWith(standins.mcp + '/authorize'), r => {
      asked = new URL(r.request().url()).searchParams;
      const to = `${asked.get('redirect_uri')}?code=anna&state=${asked.get('state')}`;
      return r.fulfill({ contentType: 'text/html', body: '<title>Shop</title>' + (comesBack ? `<script>location.replace(${JSON.stringify(to)})</script>` : 'Signed in') });
    });
    await open('#addon/skills');
    const start = page.locator('[data-key="page-start"]');
    await start.waitFor({ timeout: 60000 });
    await act('addon.start', () => start.click());
    await until(s => (s.services || []).some(x => x.addon === 'skills' && x.running === true), 'Skills running');
    await reload();
    const frame = page.frameLocator('iframe').first();
    await frame.getByRole('tab', { name: /services/i }).click();
    const row = frame.locator('tr', { hasText: 'Shop' });
    // ORCH-6599: the person's OK is a button under the whole address, no command to type
    const allow = frame.getByRole('button', { name: 'Allow Shop' });
    await row.getByText('Shop').first().click();
    await frame.getByText('It is a web service at ' + new URL(standins.mcp).host + '/mcp.').waitFor({ timeout: 20000 });
    await shot('allow');
    await act('mcp.ok', () => allow.click());
    const signIn = row.getByRole('button', { name: /^Sign in/ });
    await signIn.waitFor({ timeout: 30000 });
    const dlg = page.locator('dialog[open]');
    // 1. closed before it ended: nothing is kept
    comesBack = false;
    await act('mcp.signin.start', () => signIn.click());
    await dlg.getByText('Waiting for you to sign in').waitFor({ timeout: 20000 });
    await dlg.getByText('You sign in at ' + new URL(standins.mcp).host).waitFor({ timeout: 5000 });  // ORCH-5830
    await shot('waiting', dlg);
    await act('mcp.signin.cancel', () => dlg.getByRole('button', { name: 'Cancel' }).click());
    // 1b. ORCH-4621: the dashboard is open at its https name: the browser comes back there, nothing to paste. The page
    // here is on 127.0.0.1, so the start names the https address and the browser's way to it is played (without a cookie).
    const NAME = 'https://ws-orch.example.org';
    const config = path.join(workspace, '.orch', 'config.toml'), before = fs.readFileSync(config, 'utf8');
    must(!/^\[dashboard\]/m.test(before), 'the demo has a [dashboard] part now: add the https name to it here');
    fs.writeFileSync(config, before + `\n[dashboard]\nlisten = "127.0.0.1"\nlisten_port = 8791\nlisten_url = "${NAME}"\n`);
    const back = [];
    const named = r => {
      const b = r.request().postDataJSON();
      return b?.op === 'mcp.signin.start' ? r.continue({ postData: JSON.stringify({ ...b, args: { ...b.args, at: NAME } }) }) : r.fallback();
    };
    const arrives = async r => {
      const u = new URL(r.request().url());
      const got = await fetch(new URL(u.pathname + u.search, page.url()), { headers: { 'Sec-Fetch-Site': 'cross-site' }, redirect: 'manual' });
      const body = Buffer.from(await got.arrayBuffer());
      if (u.pathname.startsWith('/mcp/return/')) back.push({ status: got.status, text: body.toString() });  // not its style sheets
      return r.fulfill({ status: got.status, headers: Object.fromEntries(got.headers), body });
    };
    await page.route('**/api/act', named);
    await page.context().route(u => u.origin === NAME, arrives);
    await act('mcp.signin.start', () => signIn.click());
    await dlg.getByText('Waiting for you to sign in').waitFor({ timeout: 20000 });
    must(!(await dlg.getByRole('textbox').count()), 'the window asks for an address although the browser comes back by itself');
    must(asked.get('redirect_uri').startsWith(NAME + '/mcp/return/'), 'the sign-in does not come back to the https name');
    await shot('waiting-https', dlg);
    const answer = `${asked.get('redirect_uri')}?code=anna&state=${asked.get('state')}`;
    const tab = await page.context().newPage();
    await tab.goto(answer);
    await tab.getByRole('heading', { name: 'Go back to orch' }).waitFor({ timeout: 20000 });
    await dlg.getByText('anna@example.ch').waitFor({ timeout: 30000 });
    await tab.goto(answer);
    await tab.getByRole('heading', { name: 'This sign-in is not waiting any more' }).waitFor({ timeout: 20000 });
    await tab.close();
    must(back.map(b => b.status).join() === '200,410' && !back.some(b => b.text.includes(asked.get('state'))), 'a used answer was taken again, or shown: ' + back.map(b => b.status).join());
    must(!/anna@example/.test(await row.innerText()), 'the sign-in is in use before the person confirmed it');
    await act('mcp.signin.cancel', () => dlg.getByRole('button', { name: 'Cancel' }).click());
    await page.unroute('**/api/act', named);
    fs.writeFileSync(config, before);
    asked = null;
    // 2. from another computer: the wrong address is named, the right one goes on, the account is not shown
    await act('mcp.signin.start', () => signIn.click());
    const box = dlg.getByRole('textbox');
    await box.waitFor({ timeout: 20000 });
    await until(() => asked, 'the sign-in page opened');
    await box.fill('https://shop.example/done');
    await act('mcp.signin.paste', () => dlg.getByRole('button', { name: 'Finish sign-in' }).click(), { refused: true });
    await dlg.getByText('That is the address of another page.').waitFor({ timeout: 20000 });
    await box.fill(`${asked.get('redirect_uri')}?code=someone&state=${asked.get('state')}`);
    await act('mcp.signin.paste', () => dlg.getByRole('button', { name: 'Finish sign-in' }).click());
    await dlg.getByText('Account not shown').waitFor({ timeout: 20000 });
    await shot('unknown', dlg);
    // 3. another account: this time the browser comes back by itself
    comesBack = true;
    await act('mcp.signin.start', () => dlg.getByRole('button', { name: 'Use another account' }).click());
    await act('mcp.signin.status', () => dlg.getByText('anna@example.ch').waitFor({ timeout: 30000 }));
    must(asked.get('prompt') === 'select_account', 'the service was not asked for another account');
    must(!/anna@example/.test(await row.innerText()), 'the sign-in is in use before the person confirmed it');
    await shot('account', dlg);
    await act('mcp.signin.keep', () => dlg.getByRole('button', { name: 'Use this account' }).click());
    await dlg.getByText('Signed in to Shop. Helpers use it from now on.').waitFor({ timeout: 20000 });
    await shot('done', dlg);
    await dlg.getByRole('button', { name: 'Done' }).click();
    await row.getByText('Signed in as anna@example.ch').waitFor({ timeout: 20000 });
    must(!(await signIn.count()), 'the row still says Sign in');
    await reload();
    await frame.getByRole('tab', { name: /services/i }).click();
    await row.getByText('Signed in as anna@example.ch').waitFor({ timeout: 30000 });
    await shot('row');
    // 4. it runs out while a helper uses it (the record orch's MCP door writes): Sign in again on the ticket and on Home
    const waits = `import sys, time
from pathlib import Path
from orch import mcpsignin, mcpwaits, tickets
root = Path(sys.argv[1])
mcpsignin._save(root, {**mcpsignin.read(root, "shop"), "state": mcpsignin.AGAIN})
t = next(t for t in tickets.list_all(root) if t["status"] == "open")
mcpwaits.begin(root, "r_demo", "shop", t["id"], time.time() + 280)
mcpwaits.begin(root, "r_chat", "shop", tickets.ensure_general(root, "human:owner"), time.time() + 299)
print(t["id"])`;
    const tid = python(waits, workspace).trim();
    await open('#ticket/' + tid);
    const notice = page.locator('[data-key="ticket-signin-shop"]');
    await notice.getByText('Shop needs you to sign in again.').waitFor({ timeout: 20000 });
    must(/The helper waits until \d\d:\d\d\. After that it goes on without Shop\./.test(await notice.innerText()), 'the ticket does not say how long the helper waits: ' + await notice.innerText());
    await shot('again-ticket');
    await open('#chat');
    const inChat = page.locator('[data-key="chat-signin-shop"]');
    await inChat.waitFor({ timeout: 20000 });
    must(/Your answer goes on as soon as you sign in\./.test(await inChat.innerText()), 'Chat does not say its answer waits');
    await shot('again-chat');
    await open('#home');
    const need = page.locator('[data-key="signin-again-shop"]');
    await need.waitFor({ timeout: 20000 });
    const count = Number(await page.locator('[data-key="blocked-count"]').innerText());
    must(/A helper waits until/.test(await need.innerText()), 'Home does not say a helper waits');
    await shot('again-home');
    await act('mcp.signin.start', () => need.getByRole('button', { name: 'Sign in again' }).click());
    await dlg.getByText('anna@example.ch').waitFor({ timeout: 30000 });
    await act('mcp.signin.keep', () => dlg.getByRole('button', { name: 'Use this account' }).click());
    await dlg.getByText(/^Signed in to Shop\. The helper goes on with /).waitFor({ timeout: 20000 });
    await dlg.getByRole('button', { name: 'Done' }).click();
    await need.waitFor({ state: 'detached', timeout: 20000 });
    const after = page.locator('[data-key="blocked-count"]');
    must(!(await after.count()) || Number(await after.innerText()) === count - 1, 'the Blocked number did not go down');
    await open('#chat');
    must(!(await inChat.count()), 'Chat still says it needs a sign-in');
    await open('#ticket/' + tid);
    must(!(await notice.count()), 'the ticket still says it needs a sign-in');
    python('import sys; from pathlib import Path; from orch import mcpsignin; mcpsignin.forget(Path(sys.argv[1]), "shop")', workspace);
    orch('mcp', 'remove', 'shop');
    await addonOff('skills');
  },
};
