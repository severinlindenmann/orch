// ORCH-6262: Settings > Relay holds the rule for each workspace's requests, and the request card opens the whole
// message as plain text. The stand-in workspace "Kitchen" asks; Start by themselves makes the next request start
// without a card, Ask me first takes it back.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: read the whole request, then let a workspace start by itself in Settings and take it back',
  covers: ['contact.give_always', 'contact.take_back'],
  async run({ open, reload, act, must, orch, orchAsPerson, python, workspace, standins, until, page, shot }) {
    const r = standins.relay, stamp = String(Date.now()).slice(-6);
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    const inbox = path.join(workspace, '.orch', 'inbox');
    fs.mkdirSync(inbox, { recursive: true });
    const asks = (name, said) => {
      const mid = 'm_' + name + stamp;
      fs.writeFileSync(path.join(inbox, mid + '.json'), JSON.stringify({ schema: 'orch.msg/1', id: mid, from: 'ws_kitchen001',
        to: r.workspace, type: 'text', created_at: new Date().toISOString().slice(0, 19) + 'Z', body: { text: said } }));
      const got = orch('relay', 'inbox'), found = JSON.parse(orch('relay', 'pickups', '--json'));
      const one = (Array.isArray(found) ? found : found.pickups || []).find(x => x.id === mid);
      must(one && one.ticket, 'the request made no ticket: ' + got.slice(0, 600));
      return one.ticket;
    };
    const live = () => JSON.parse(python('import json, sys; from pathlib import Path; from orch import grants\n' +
      'print(json.dumps(grants.start_rule(Path(sys.argv[1]), "ws_kitchen001")["starts"]))', workspace));

    const first = asks('wholekitchen', 'Bake forty rolls for Friday.\n\nThe list: https://example.org/rolls\n![x](https://example.org/x.png)');
    await open('#ticket/' + first);
    const card = page.locator('.next-question');
    await card.waitFor({ timeout: 30000 });
    must(!/Always start theirs/.test(await card.innerText()), 'the card still offers Always');
    const whole = card.locator('details.disclosure');
    must(!/example\.org/.test(await card.locator('[data-key^="request-words-"]').innerText()), 'more than the first line shows');
    await whole.locator('summary').click();
    const words = whole.locator('.plain-message');
    must(/!\[x\]\(https:\/\/example\.org\/x\.png\)/.test(await words.innerText()), 'the message is not shown as it was written');
    must(!(await card.locator('a[href*="example.org"], img[src*="example.org"]').count()), 'a link or picture of the message is live');
    await shot('request-whole');
    await open('#review?card=' + encodeURIComponent('core:q:' + first + ':q1'));
    const review = page.locator('.swipe-card:not([aria-hidden])').filter({ hasText: 'Kitchen asks' });
    await review.waitFor({ timeout: 30000 });
    await review.locator('details.disclosure summary').click();
    must(/!\[x\]\(https:\/\/example\.org\/x\.png\)/.test(await review.locator('.plain-message').innerText()), 'Review does not open the whole message');
    must(!(await review.locator('a[href*="example.org"], img[src*="example.org"]').count()), 'a link or picture of the message is live in Review');
    await shot('request-whole-review');
    await open('#ticket/' + first);
    await act('answer', () => card.locator('.answer-option').filter({ hasText: 'Do it' }).click());

    const line = page.locator('[data-key="request-rule"]');
    await line.waitFor({ timeout: 30000 });
    await shot('request-rule-line');
    await line.getByRole('link', { name: 'Settings' }).click();
    const row = page.locator('[data-key="phone-ws-ws_kitchen001"]');
    await row.waitFor({ timeout: 30000 });
    const ask = row.getByRole('button', { name: 'Ask me first' }), start = row.getByRole('button', { name: 'Start by themselves' });
    must(await ask.getAttribute('aria-pressed') === 'true', 'Kitchen does not ask first to begin with');
    await shot('relay-rule-ask');
    await act('contact.give_always', () => start.click());
    must(live() === true, 'Start by themselves was not saved');
    await reload();
    await row.waitFor({ timeout: 30000 });
    must(await start.getAttribute('aria-pressed') === 'true', 'the rule does not show after a reload');
    await shot('relay-rule-start');

    const second = asks('rulekitchen0', 'And ten buns.');
    await until(s => (s.tickets || []).some(t => t.id === second), 'the second request');
    await open('#ticket/' + second);
    await line.waitFor({ timeout: 30000 });
    must(/Started by itself/.test(await line.innerText()), 'the ticket does not say the rule started it');
    must(!(await page.locator('.next-question').count()), 'the second request still asks');
    await shot('request-started-by-rule');

    await open('#settings/contacts');
    await act('contact.take_back', () => ask.click());
    must(live() === false, 'Ask me first left the rule on');
    await reload();
    await row.waitFor({ timeout: 30000 });
    must(await ask.getAttribute('aria-pressed') === 'true', 'the row does not say Ask me first after a reload');
  },
};
