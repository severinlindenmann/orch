// ORCH-4619: sign in to an MCP server from the Skills page, against the stand-in server of server.py. The browser comes
// back by itself, or (another computer) the person pastes the address of the last page. Nothing is kept before the person
// says whose account it is. The service's sign-in page is played here: it is never a real one.
module.exports = {
  name: 'Skills: sign in to an MCP server, see the account, use it',
  covers: ['mcp.signin.start', 'mcp.signin.status', 'mcp.signin.paste', 'mcp.signin.keep', 'mcp.signin.cancel'],
  async run({ page, open, reload, act, must, orch, python, workspace, until, standins, addonOn, addonOff, shot }) {
    addonOn('skills');
    orch('mcp', 'add', 'shop', '--url', standins.mcp + '/mcp', '--label', 'Shop');
    // the person's OK at a terminal, played as in the workspace tests (fixture `person`): this demo workspace only
    python('import sys; from pathlib import Path; from orch import mcplist, msgtrust; msgtrust._is_tty = lambda: True; mcplist.approve(Path(sys.argv[1]), "shop")', workspace);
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
    const signIn = row.getByRole('button', { name: /^Sign in/ });
    await signIn.waitFor({ timeout: 30000 });
    const dlg = page.locator('dialog[open]');
    // 1. closed before it ended: nothing is kept
    comesBack = false;
    await act('mcp.signin.start', () => signIn.click());
    await dlg.getByText('Waiting for you to sign in').waitFor({ timeout: 20000 });
    await shot('waiting', dlg);
    await act('mcp.signin.cancel', () => dlg.getByRole('button', { name: 'Cancel' }).click());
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
    python('import sys; from pathlib import Path; from orch import mcpsignin; mcpsignin.forget(Path(sys.argv[1]), "shop")', workspace);
    orch('mcp', 'remove', 'shop');
    await addonOff('skills');
  },
};
