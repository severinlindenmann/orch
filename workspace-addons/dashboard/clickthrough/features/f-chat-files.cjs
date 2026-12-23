// Files and links of a chat (ORCH-4589, draft E of ORCH-4569, round 6 point 16): a person asks the helper, the
// helper reads and changes files, writes a web page and reads a guide; "Files and links" in the chat's top line
// shows the count and opens the panel with Key files (plain name, folder in grey, See change), Pages (a frame that
// runs no script) and Links (title, real site, one line). See change, a file, the page and a link each open big;
// Escape closes the top layer and focus goes back. No helper runs here: the helper's conversation (GET /api/talk)
// and the checked file view (GET /api/chat-file) are stand-ins; the answer is written with `orch chat reply`.
module.exports = {
  name: 'Chat: Files and links panel with See change, a live page and link cards',
  covers: ['page:chat'],
  async run({ page, open, reload, act, must, orch, until, shot }) {
    const words = 'Is the sign-up form ready for Thursday?';
    await open('#chat');
    await page.locator('.chat-page [data-hc="new"]').first().click();
    await page.locator('.chat-page textarea[data-thread]').fill(words);
    await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
    orch('chat', 'reply', 'Yes, it is ready. The form sent to an old address; I changed it. The guide: [Sending mail from a form](https://docs.example.org/forms/mail).');
    const state = await until(s => (s.chat?.chats || []).some(c => c.title === words && c.count >= 2), 'the answer in its chat');
    const cid = state.chat.chats.find(c => c.title === words).id;
    const said = (state.chat.messages || []).find(m => m.text === words), t0 = Date.parse(said.at) + 100;
    const iso = s => new Date(t0 + s * 100).toISOString();
    const steps = [
      { id: 's1', at: iso(0), end: iso(1), state: 'ok', words: 'Read signup.test.js', tool: 'Read', file: { path: 'tests/signup.test.js', key: 'k1' } },
      { id: 's2', at: iso(1), end: iso(2), state: 'ok', words: 'Edited signup.js', tool: 'Edit', file: { path: 'forms/signup.js', key: 'k2' }, plus: 1, minus: 1, change: true },
      { id: 's3', at: iso(2), end: iso(3), state: 'ok', words: 'Wrote thank-you.html', tool: 'Write', file: { path: 'site/thank-you.html', key: 'k3' }, plus: 9, change: true },
      { id: 's4', at: iso(3), end: iso(4), state: 'ok', words: 'Read a web page example.org', tool: 'WebFetch', url: 'https://example.org/newsletter' },
    ];
    await page.route('**/api/talk/**', route => route.fulfill({ status: 200, contentType: 'application/json',
      body: JSON.stringify({ available: true, more: false, turns: [{ w: 'h', text: 'Yes, it is ready.', at: iso(5), steps, out: [{ kind: 'preview', url: 'http://127.0.0.1:5173/form', at: iso(4) }] }] }) }));
    const files = {
      'tests/signup.test.js': { kind: 'code', text: "test('the form sends to the support inbox', async () => {\n  expect(sent.to).toBe('support@example.org');\n});\n" },
    };
    let changeRead = 0;
    await page.route('**/api/chat-file/**', route => {
      const q = new URL(route.request().url()).searchParams;
      if (q.get('s') === 's2') { changeRead++; return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ found: true, name: 'forms/signup.js', text: "- to: 'office@example.org',\n+ to: 'support@example.org',", cut: false }) }); }
      if (q.get('raw') === '1' && q.get('p') === 'site/thank-you.html') return route.fulfill({ status: 200, contentType: 'text/html', body: '<h1 style="font:600 20px sans-serif;text-align:center">Thanks for joining the newsletter.</h1><p style="text-align:center;font:14px sans-serif">The first newsletter arrives on Thursday.</p>' });
      const f = files[q.get('p')];
      return route.fulfill({ status: f ? 200 : 404, contentType: 'application/json', body: JSON.stringify(f ? { found: true, name: q.get('p').split('/').pop(), cut: false, ...f } : { found: false }) });
    });
    await open('#chat/' + cid);
    await reload();

    const btn = page.locator('.chat-page [data-key="chf-btn"]');
    await btn.waitFor();
    // 2 files (the test it read, the form it changed) + 2 pages (the one it wrote, the one it serves) + 2 links
    must((await btn.innerText()).replace(/\s+/g, ' ').includes('Files and links 6'), 'the button does not say Files and links 6: ' + (await btn.innerText()));
    await btn.click();
    const panel = page.locator('.chat-page .chat-fl');
    await panel.waitFor();
    must(await page.locator('.chat-page [data-key="chf-close"]').evaluate(el => el === document.activeElement), 'focus is not on Close when the panel opens');
    const form = panel.locator('.chat-fl-file').filter({ has: page.locator('[data-key="chf-file-wf:k2"]') });
    const read = panel.locator('.chat-fl-file').filter({ has: page.locator('[data-key="chf-file-wf:k1"]') });
    must((await form.innerText()).includes('forms/signup.js · Changed · +1 −1'), 'the changed file does not show its folder and what changed');
    must(await form.getByRole('button', { name: 'See change' }).isVisible(), 'the changed file has no See change');
    must(!(await read.getByRole('button', { name: 'See change' }).count()), 'a file it only read has See change');
    const frame = panel.locator('[data-key="chf-page-wf:k3"] iframe');
    await frame.waitFor();
    must((await frame.getAttribute('sandbox')) === '', 'the page preview may run scripts');
    must(((await frame.getAttribute('src')) || '').includes('raw=1'), 'the page preview is not the locked page address');
    const links = panel.locator('.link-card');
    must((await links.count()) === 2, 'there are not two link cards');
    must((await links.first().innerText()).includes('The helper read this page.'), 'the page the helper read is not the first link');
    must((await links.last().innerText()).includes('docs.example.org'), 'a link card does not show its site');
    await shot('panel', panel);

    // the page it serves on this computer: the button here; seen from another device only its address (ORCH-4849)
    const local = panel.locator('[data-key="chf-page-http://127.0.0.1:5173/form"]');
    must((await local.getByRole('link', { name: 'Open in a new tab' }).getAttribute('href')) === 'http://127.0.0.1:5173/form', 'the local page has no button on its own computer');
    const elsewhere = on => page.evaluate(v => {
      const p = window.OrchPlaces;
      if (v) { window.testIsLocal = p.isLocal; p.isLocal = () => false; } else { p.isLocal = window.testIsLocal; delete window.testIsLocal; }
      render();
    }, on);
    await elsewhere(true);
    await local.getByText("Runs on the workspace's computer").waitFor();
    must(!(await panel.locator('a[href*="127.0.0.1:5173"], a[href*="localhost"]').count()), 'from another device the local page is still a link');
    await shot('panel-elsewhere', panel);
    await elsewhere(false);
    await local.getByRole('link', { name: 'Open in a new tab' }).waitFor();

    // See change opens the change big; Escape closes it and leaves the panel open
    await form.getByRole('button', { name: 'See change' }).click();
    const big = page.locator('dialog.result-overlay[open]');
    await big.waitFor();
    must((await big.innerText()).includes("support@example.org"), 'See change does not show the change');
    must(changeRead === 1, 'the change was not read on the click');
    await shot('see-change');
    await page.keyboard.press('Escape');
    await big.waitFor({ state: 'detached' }).catch(() => {});
    must(await panel.isVisible(), 'Escape on the big view closed the panel too');

    // a file it read opens big with its text
    must((await read.innerText()).includes('Signup test'), 'the file it read has no plain name');
    await read.locator('.chat-fl-main').click();
    await big.waitFor();
    must((await big.innerText()).includes('support inbox'), 'the file it read does not open with its text');
    await page.keyboard.press('Escape');
    await big.waitFor({ state: 'detached' }).catch(() => {});

    // the page opens big
    await panel.locator('[data-key="chf-page-wf:k3"] .result-open, [data-key="chf-page-wf:k3"] button').first().click();
    await big.waitFor();
    await shot('page-big');
    await page.keyboard.press('Escape');
    await big.waitFor({ state: 'detached' }).catch(() => {});

    // a link opens big with Copy link and Open in a new tab; Escape gives focus back to the card
    const card = links.first();
    await card.click();
    const ld = page.locator('dialog[data-key="chf-link-big"][open]');
    await ld.waitFor();
    must(await ld.getByRole('button', { name: 'Copy link' }).isVisible(), 'the link has no Copy link');
    const tab = ld.getByRole('link', { name: 'Open in a new tab' });
    must((await tab.getAttribute('rel')) === 'noopener noreferrer', 'Open in a new tab has no noopener');
    await shot('link-big');
    await page.keyboard.press('Escape');
    await ld.waitFor({ state: 'detached' });
    must(await card.evaluate(el => el === document.activeElement), 'focus did not go back to the link card');

    // Escape in the panel closes it, focus back on the button
    await page.keyboard.press('Escape');
    await panel.waitFor({ state: 'detached' });
    must(await btn.evaluate(el => el === document.activeElement), 'focus did not go back to Files and links');
    must((await btn.getAttribute('aria-expanded')) === 'false', 'the button still says expanded');

    // on a phone the panel is a sheet from below
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(300);
    await page.locator('.chat-page [data-key="chf-btn"]').click();
    const sheet = page.locator('dialog.chat-fl-sheet[open]');
    await sheet.waitFor();
    must((await sheet.locator('.chat-fl-file').count()) >= 2, 'the phone sheet has no files');
    await page.keyboard.press('Escape');
    await sheet.waitFor({ state: 'detached' });
    await page.setViewportSize({ width: 1280, height: 800 });
  },
};
