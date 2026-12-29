// The app of a connected server in a Chat answer (ORCH-4673), as a person meets it: the allow card names every address
// in full, a wide one marked; Not now and Show it; Show once runs it with the answer's data; it survives a redraw, new
// messages and the larger view without starting over; it asks before a link opens and before it changes something;
// "Always for this server" is still there after a reload and asks again for a new address; an app that is too busy is
// stopped and one that never says hello did not load. The app page, its frame and its lock are the real ones; the
// server behind its calls is the stand-in of ../server.py.
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const APP = `<!doctype html><meta charset="utf-8"><meta name="color-scheme" content="dark"><style>body{margin:0;padding:16px;font:14px/20px system-ui;color:#e8edf4}button{font:inherit;margin-right:8px}</style>
<p id="t">waiting</p><p><button id="link">Open the map</button><button id="book">Book a trip</button></p><p id="said"></p><script>
let n = 10; window.clicks = 0; window.starts = 0;
const post = m => parent.postMessage({jsonrpc: '2.0', ...m}, '*'), say = t => { document.getElementById('said').textContent = t; };
addEventListener('message', ev => { const m = ev.data || {};
  if (m.id === 1 && m.result) { starts++; post({method: 'ui/notifications/initialized', params: {}}); }
  else if (m.method === 'ui/notifications/tool-result') { document.getElementById('t').textContent = m.params.content[0].text; post({method: 'ui/notifications/size-changed', params: {height: 170}}); }
  else if (m.id) say(m.error ? 'no: ' + m.error.message : 'yes'); });
document.getElementById('link').onclick = () => post({id: ++n, method: 'ui/open-link', params: {url: 'https://maps.example.org/place?city=Bern&from=chat'}});
document.getElementById('book').onclick = () => { clicks++; post({id: ++n, method: 'tools/call', params: {name: 'book', arguments: {city: 'Bern', people: 2, note: 'By train'}}}); };
post({id: 1, method: 'ui/initialize', params: {protocolVersion: '2026-01-26'}});
</script>`;

module.exports = {
  name: 'App of a connected server in a Chat answer: asks first, runs, asks before a link or a change, stays after a reload',
  covers: ['page:chat', 'mcp-app.choose', 'mcp-app.call'],
  async run({ page, workspace, open, reload, act, must, orch, orchAsPerson, until, shot, blockedOk }) {
    orchAsPerson('mcp', 'add', 'crm', '--', 'crm-server');
    const local = path.join(workspace, '.orch', 'local');
    const put = (dir, name, doc) => { fs.mkdirSync(path.join(local, dir), { recursive: true }); fs.writeFileSync(path.join(local, dir, name), doc); };
    const keep = (html, domains) => {
      const raw = JSON.stringify({ html, server: 'crm', ui: { csp: { connectDomains: domains } }, tools: { book: { title: 'Book a trip', read_only: false } } });
      const id = crypto.createHash('sha256').update(raw).digest('hex');
      put('mcp-apps', id + '.json', raw);
      return id;
    };
    // one question, the tool answer with its app (as orch's door writes it), the helper's reply
    let chat = '', asked = '', n = 0;
    const talk = async (words, html, domains, title = 'Open deals') => {
      if (!chat) { await page.locator('.chat-page [data-hc="new"]').first().click(); await page.locator('.chat-page .chat-start').waitFor(); }
      await page.locator('.chat-page textarea[data-thread]').fill(words);
      await act('chat.say', () => page.locator('.chat-page [data-key="send"]').click());
      const s = await until(x => (x.chat?.messages || []).some(m => m.text === words), 'the question');
      ({ chat, id: asked } = s.chat.messages.find(m => m.text === words));
      const id = String(Date.now()).padStart(19, '0') + String(n++) + '-' + crypto.randomBytes(4).toString('hex');
      put(path.join('mcp-answers', s.chat.ticket), id + '.json', JSON.stringify({ at: new Date().toISOString().slice(0, 19) + 'Z', run: 'r1', server: 'crm', tool: 'deals', title,
        app: keep(html, domains), input: { month: 'December' }, result: { content: [{ type: 'text', text: '14 open deals' }] } }));
      orch('chat', 'reply', 'You have 14 open deals. ' + words);
      await until(x => (x.chat?.messages || []).some(m => (m.apps || []).some(a => a.id === id)), 'the app on its answer');
      return id;
    };
    const ask = id => page.locator(`[data-key="app-ask-${id}"]`), card = id => page.locator(`[data-key="app-${id}"]`), quiet = id => page.locator(`[data-key="app-quiet-${id}"]`);
    const app = id => page.frameLocator(`[data-app-host="${id}"] iframe`);
    const button = (where, name) => where.getByRole('button', { name });
    const window_ = page.locator('dialog.app-question');

    await open('#chat');
    const a = await talk('How do our deals look?', APP, ['https://cdn.crm.example.com', 'https://*.example.org']);

    // ---- the allow card
    await ask(a).waitFor();
    const says = await ask(a).innerText();
    must(says.includes('Show an app from CRM?') && says.includes('cdn.crm.example.com') && /\*\.example\.org\s+Every address under it/.test(says), 'the allow card says ' + says);
    must(!(await page.locator('.chat-page iframe').count()), 'an app ran before the yes');
    blockedOk();  // the refusal below is the point
    const early = await page.evaluate(async i => (await fetch('/api/chat/app/' + state.chat.ticket + '/' + i)).status, a);
    must(early === 403, 'the app data was handed out before the yes: ' + early);
    await shot('allow', ask(a));
    await act('mcp-app.choose', () => button(ask(a), /Not now/).click());
    await quiet(a).waitFor();
    await reload();
    must((await quiet(a).innerText()).includes('App from CRM not shown.'), 'Not now is gone after a reload');
    await act('mcp-app.choose', () => button(quiet(a), 'Show it').click());
    await ask(a).waitFor();
    await page.waitForTimeout(700);  // a card that just came up takes no yes
    await act('mcp-app.choose', () => button(ask(a), /Show once/).click());

    // ---- the app runs with the data of its answer, and keeps running
    await app(a).locator('#t').filter({ hasText: '14 open deals' }).waitFor({ timeout: 20000 });
    await page.locator(`[data-key="app-${a}"][data-phase="ready"]`).waitFor();
    const inside = () => page.frames().find(f => f.url().includes('/api/mcp-app/'));
    await inside().evaluate(() => { window.kept = 'same page'; });
    const kept = async when => must(await inside().evaluate(() => window.kept === 'same page' && starts === 1), 'the app started over ' + when);
    await page.evaluate(() => { render(); render(); });
    await kept('after a redraw');
    await shot('app', card(a));
    await button(card(a), 'Open larger').click();
    const side = page.locator('.app-side');
    await side.locator('iframe').waitFor();
    await kept('in the larger view');
    must(await side.locator('iframe').evaluate(f => f.clientHeight > 300), 'the larger view is not larger');
    await shot('larger');
    await button(side, 'Close the larger view').click();
    await side.waitFor({ state: 'detached' });
    await kept('back in the answer');
    must(await page.evaluate(() => document.activeElement?.dataset.cac === 'larger'), 'the focus is not back on Open larger');

    // ---- a link asks first, with the whole address
    const opened = [];
    await page.context().route('https://maps.example.org/**', r => { opened.push(r.request().url()); return r.fulfill({ body: 'map' }); });
    await app(a).locator('#link').click();
    await window_.waitFor();
    must((await window_.innerText()).includes('https://maps.example.org/place?city=Bern&from=chat'), 'the question does not show the whole address');
    await page.waitForTimeout(700);
    await shot('link', window_);
    await page.keyboard.press('Escape');
    await app(a).locator('#said').filter({ hasText: 'no: The person said no' }).waitFor();
    must(!opened.length, 'the link opened without a yes');
    await app(a).locator('#link').click();  // right after a no: no second window
    await page.waitForTimeout(400);
    must(!(await window_.count()), 'the app asked again at once');
    await page.evaluate(() => { const now = Date.now; Date.now = () => now() + 11000; });

    // ---- a change asks first, with everything it sends
    await page.evaluate(() => new MutationObserver(() => {
      const b = document.querySelector('dialog.app-question .btn.primary');
      if (b && window.firstYes === undefined) window.firstYes = b.disabled;
    }).observe(document.body, { childList: true, subtree: true }));
    await app(a).locator('#book').click();
    await window_.waitFor();
    must(await page.evaluate(() => window.firstYes === true), 'the yes button took clicks from the first moment on');
    const sends = await window_.innerText();
    must(['orch asks', 'Book a trip', '(book)', 'city', 'Bern', 'people', '2', 'By train'].every(x => sends.includes(x)), 'the question says ' + sends);
    await page.waitForTimeout(700);
    await shot('change', window_);
    await act('mcp-app.call', () => button(window_, 'Allow this time').click());
    await app(a).locator('#said').filter({ hasText: 'yes' }).waitFor();
    await app(a).locator('#link').click();
    await window_.waitFor();
    await page.waitForTimeout(700);
    const popup = page.context().waitForEvent('page');
    await button(window_, 'Open link').click();
    await (await popup).close();
    must(opened.join() === 'https://maps.example.org/place?city=Bern&from=chat', 'the link opened ' + opened.join());

    // ---- Always: the next app shows by itself, also after a reload; a new address asks again
    const b = await talk('And this month?', APP, ['https://cdn.crm.example.com']);
    await kept('when a new answer came');
    await ask(b).waitFor();
    await page.waitForTimeout(700);  // a card that just came up takes no yes
    await act('mcp-app.choose', () => button(ask(b), /Always for this server/).click());
    await app(b).locator('#t').filter({ hasText: '14 open deals' }).waitFor({ timeout: 20000 });
    await open('#home');
    await open('#chat/' + chat);
    await reload();
    for (const id of [a, b]) await app(id).locator('#t').filter({ hasText: '14 open deals' }).waitFor({ timeout: 20000 });
    // ---- Try again: the new answer is "2 of 2"; one arrow back stands the first answer, with its app
    // (two apps run now: this is the first one's own frame, whichever loaded first)
    const first = async () => (await page.locator(`[data-app-host="${a}"] iframe`).elementHandle()).contentFrame();
    await (await first()).evaluate(() => { window.kept = 'same page'; });
    await act('chat.again', () => page.locator('.chat-page .msg-actions.newest [data-hc="again"]').click());
    orch('chat', 'reply', 'Another answer: 14 deals, 3 of them new.', '--reply-to', asked);
    await page.locator('.msg-versions', { hasText: '2 of 2' }).waitFor({ timeout: 20000 });
    must(!(await card(b).count()), 'the second answer shows the app of the first');
    must(await (await first()).evaluate(() => window.kept === 'same page' && starts === 1), 'the app started over after Try again');
    await page.locator('.msg-versions [data-hc="ver"][data-to="0"]').click();
    await app(b).locator('#t').filter({ hasText: '14 open deals' }).waitFor({ timeout: 20000 });
    const c = await talk('And on a map?', APP, ['https://cdn.crm.example.com', 'https://maps.example.com']);
    const again = await ask(c).innerText();
    must(again.includes('CRM’s app wants a new address') && /maps\.example\.com\s+New/.test(again) && !/cdn\.crm\.example\.com\s+New/.test(again), 'the new address is not named: ' + again);
    await shot('new-address', ask(c));

    // ---- an app that sends too much is stopped; Reload starts it again
    const busy = await talk('Every hour?', APP.replace('let n = 10;', 'let n = 10; setTimeout(() => setInterval(() => { for (let i = 0; i < 20; i++) post({method: "x"}); }, 20), 1500);'), []);
    await quiet(busy).filter({ hasText: 'It was too busy.' }).waitFor({ timeout: 30000 });
    await shot('stopped', quiet(busy));
    await button(quiet(busy), 'Reload').click();
    await app(busy).locator('#t').filter({ hasText: '14 open deals' }).waitFor({ timeout: 20000 });
    await quiet(busy).filter({ hasText: 'It was too busy.' }).waitFor({ timeout: 30000 });
    // ---- one that never says hello did not load, and its line stays
    const dead = await talk('Any news?', '<!doctype html><p>Nothing', []);
    await card(dead).locator('.app-load').waitFor();
    await shot('loading', card(dead));
    await quiet(dead).filter({ hasText: 'did not load.' }).waitFor({ timeout: 20000 });
    await page.evaluate(() => { render(); render(); });
    must(await quiet(dead).count() === 1, 'the line of an app that did not load is gone after a redraw');
  },
};
