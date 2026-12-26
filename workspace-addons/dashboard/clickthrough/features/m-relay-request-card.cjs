// A request from another workspace (ORCH-6261, draft A): the stand-in workspace "Kitchen" asks this one to do
// something. Its ticket shows three tiles, nothing preselected and no Discard; Decline tells Kitchen "Not taken on"
// and closes the ticket; Add a reason sends one line after it. Both are still there after a reload.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: decline a request from another workspace and add a reason',
  covers: ['request.reason'],
  async run({ open, reload, act, must, text, orch, orchAsPerson, workspace, standins, until, page, shot }) {
    const r = standins.relay, id = 'm_kitchenask' + String(Date.now()).slice(-6), words = 'Please bake forty rolls for Friday.';
    orchAsPerson('addon', 'add', 'relay', '--yes');   // always: an earlier click-through may have turned it off
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    // the message as orch keeps a checked one (the stand-in relay signs nothing); handling it is the real thing
    const inbox = path.join(workspace, '.orch', 'inbox');
    fs.mkdirSync(inbox, { recursive: true });
    fs.writeFileSync(path.join(inbox, id + '.json'), JSON.stringify({ schema: 'orch.msg/1', id, from: 'ws_kitchen001',
      to: r.workspace, type: 'text', created_at: new Date().toISOString().slice(0, 19) + 'Z', body: { text: words } }));
    const got = orch('relay', 'inbox');
    const mine = JSON.parse(orch('relay', 'pickups', '--json')), rows = Array.isArray(mine) ? mine : mine.pickups;
    const row = (rows || []).find(x => x.id === id);
    must(row && row.ticket, 'the request made no ticket: ' + got.slice(0, 600));

    await open('#ticket/' + row.ticket);
    const card = page.locator('.next-question');
    await card.waitFor({ timeout: 30000 });
    must((await card.innerText()).includes(words), 'the card does not show their words');
    const tiles = card.locator('.answer-option');
    must((await tiles.locator('strong').allInnerTexts()).join(',') === 'Do it,Answer only,Decline', 'the three choices are not the tiles');
    must(!(await card.locator('.answer-option.suggested').count()), 'a choice is preselected');
    must(!(await card.getByRole('button', { name: /Discard/ }).count()), 'Discard is still on the card');
    await shot('request-card');
    await act('answer', () => tiles.filter({ hasText: 'Decline' }).click());

    await reload();
    const declined = page.locator('[data-key="request-declined"]');
    await declined.waitFor({ timeout: 30000 }).catch(async () => { throw new Error('the ticket does not say Declined:\n' + (await text()).slice(0, 600)); });
    await declined.getByRole('button', { name: 'Add a reason' }).click();
    await declined.getByRole('textbox').fill('The oven is being repaired.');
    await act('request.reason', () => declined.getByRole('button', { name: 'Send' }).click());
    await reload();
    await until(s => (s.tickets || []).some(t => t.id === row.ticket), 'the ticket');
    must(/Reason sent: The oven is being repaired\./.test(await declined.innerText()), 'the reason is not on the ticket after a reload');
  },
};
