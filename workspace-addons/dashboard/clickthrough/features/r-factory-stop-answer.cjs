// ORCH-6916: the last stop of a Factory order is a short list; Send back asks what should change and the helper gets the words.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Factory: a stop is a short list, and Send back asks what should change',
  covers: ['addon.start', 'answer'],
  async run({ page, open, reload, must, act, orch, orchAsPerson, addonOn, addonOff, until, workspace, shot, slowOk }) {
    await addonOn('factory');
    const repo = path.resolve(__dirname, '..', '..', '..', '..');
    const proposal = JSON.parse(fs.readFileSync(path.join(repo, 'contracts/examples/factory-proposal/valid-run.json'), 'utf8'));
    proposal.line = [{ stage: 'ship', stop: true, why: 'You decide whether it goes out.' }];
    proposal.tasks = [{ slug: 'flyer', title: 'Flyer', role: 'builder', stage: 'ship', proves: [0, 1] }];
    proposal.ship = { does: 'Sends the flyer to the printer.', undo: 'Call the printer before noon.' };
    const file = path.join(workspace, 'proposal-stop.json');
    const give = (doc, ...words) => {
      fs.writeFileSync(file, JSON.stringify(doc));
      try { return JSON.parse(orch('factory', ...words, '--file', file, '--json')); } finally { fs.unlinkSync(file); }
    };
    const order = JSON.parse(orch('factory', 'idea', 'Flyer for the opening', '--json')).order;
    orchAsPerson('answer', order, give(proposal, 'propose', order).question, 'Start', '--via', 'dashboard');
    orch('factory', 'next', order, '--json');
    orchAsPerson('ticket', 'status', JSON.parse(orch('factory', 'crew', 'add', order, 'flyer', '--json')).ticket, 'done');
    give({ schema: 'orch.factory.proposal/1', kind: 'stop', stage: 'ship', items: [{ title: 'Send the flyer to the printer', tag: 'cant-undo' }], checked: ['Spelling', 'Prices'] }, 'stop', order);

    slowOk(/^\/addon\/factory\/api\/(order\/t_[a-z0-9]+|home)$/);
    await open('#addon/factory');
    const start = page.locator('[data-key="page-start"]');
    await start.waitFor({ timeout: 60000 });
    await act('addon.start', () => start.click());
    await until(s => (s.services || []).some(x => x.addon === 'factory' && x.running === true), 'Factory running');
    await reload();
    await open('#addon/factory/#/order/' + order + '/stop/1');
    await page.frameLocator('iframe.embed').getByRole('button', { name: 'Answer' }).click({ timeout: 60000 });
    const card = page.locator('dialog[open] .qcard');
    await card.waitFor();
    const said = (await card.innerText()).replace(/\s+/g, ' ');
    must(/Needs you .*Send the flyer to the printer\? This cannot be undone\. Ship it Sends the flyer to the printer Undo Call the printer before noon Checked Spelling, Prices/.test(said), 'the stop is not a short list: ' + said);
    await shot('list');
    await card.getByRole('button', { name: 'Send back' }).first().click();
    const words = card.getByLabel('What should change? You can leave it empty.');
    await words.fill('Shorter, and add a map');
    await shot('send-back');
    await act('answer', async () => { await words.press('Enter'); await card.getByText("Answering 'Send back: Shorter, and add a map'...").waitFor(); });
    await until(s => (s.tickets || []).some(t => t.id === order && (t.questions || []).some(q => q.answer === 'Send back: Shorter, and add a map')), 'the answer on the order');
    const next = JSON.parse(orch('factory', 'next', order, '--json'));
    must(JSON.stringify(next.comments) === '["Shorter, and add a map"]', 'the helper did not get the words: ' + JSON.stringify(next));
    orchAsPerson('stop');
    await open('#home');
    await addonOff('factory');
  },
};
