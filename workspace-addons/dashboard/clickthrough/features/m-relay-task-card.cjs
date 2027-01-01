// ORCH-6254: a task another workspace hands over asks the same card as a request (two tiles: Do it, Decline), and a
// talk that went on by itself more than twice waits on one question (Go on, Stop here).
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Relay: a handed-over task asks like a request, and a talk that runs by itself waits for you',
  covers: ['answer'],
  async run({ open, reload, act, must, orch, orchAsPerson, workspace, standins, page, shot }) {
    const r = standins.relay, stamp = String(Date.now()).slice(-6);
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    const inbox = path.join(workspace, '.orch', 'inbox');
    fs.mkdirSync(inbox, { recursive: true });
    const arrives = (id, type, body, more = {}) => {
      fs.writeFileSync(path.join(inbox, id + '.json'), JSON.stringify({ schema: 'orch.msg/1', id, from: 'ws_kitchen001',
        to: r.workspace, type, created_at: new Date().toISOString().slice(0, 19) + 'Z', body, ...more }));
      return orch('relay', 'inbox');
    };
    const tickets = () => JSON.parse(orch('ticket', 'list', '--all', '--json'));
    const ticketOf = word => { const all = tickets(); return (Array.isArray(all) ? all : all.tickets).find(t => t.title.includes(word)); };

    arrives('m_kitchentsk' + stamp, 'delegate', { title: 'Order flour ' + stamp, text: 'Twenty kilos, for Friday.' });
    const task = ticketOf('Order flour ' + stamp);
    must(task, 'the task made no ticket');
    await open('#ticket/' + task.id);
    const card = page.locator('.next-question');
    await card.waitFor({ timeout: 30000 });
    const tiles = card.locator('.answer-option');
    must((await tiles.locator('strong').allInnerTexts()).join(',') === 'Do it,Decline', 'the task card has not the two tiles');
    await shot('task-card');
    await act('answer', () => tiles.filter({ hasText: 'Do it' }).click());

    // ORCH-6913: Do it starts the helper at once, with no Automation here
    await page.getByRole('button', { name: 'Stop', exact: true }).first().waitFor({ timeout: 30000 });
    await shot('task-started');

    arrives('m_kitchenloop' + stamp, 'text', { text: 'And which brand of flour? ' + stamp, via: 'helper', hops: 3 },
      { ticket: task.id });
    await reload();
    const loop = page.locator('.next-question').filter({ hasText: 'answered each other' });
    await loop.waitFor({ timeout: 30000 });
    await shot('loop-card');
    await act('answer', () => loop.locator('.answer-option, button').filter({ hasText: 'Stop here' }).first().click());
  },
};
