// Factory: "Ask another workspace" at a stop (ORCH-6615). Only a signed-in person adds a workspace to a chat, so the
// person's proof has to go from this page through orch and the Factory add-on to the command that adds it. The stand-in
// workspace "Kitchen" is asked; the stop then shows the ask, and Kitchen is in the ask ticket's chat.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Factory: Ask another workspace at a stop adds that workspace and sends the question',
  covers: ['addon.start', 'addon.act'],
  async run({ page, open, reload, must, text, act, orch, orchAsPerson, addonOn, addonOff, until, workspace, standins, shot, slowOk }) {
    const r = standins.relay;
    orchAsPerson('addon', 'add', 'relay', '--yes');
    if (!fs.existsSync(path.join(workspace, '.orch', 'secrets', 'relay.json'))) {
      orchAsPerson('relay', 'connect', r.url, '--workspace', r.workspace, '--token', r.token);
    }
    orchAsPerson('relay', 'refresh');
    await addonOn('factory');
    const repo = path.resolve(__dirname, '..', '..', '..', '..');
    const proposal = JSON.parse(fs.readFileSync(path.join(repo, 'contracts/examples/factory-proposal/valid-run.json'), 'utf8'));
    proposal.line = [
      { stage: 'build', stop: true, why: 'You look at it before it ships.' },
      { stage: 'ship', stop: true, why: 'You decide whether it goes live.' },
    ];
    proposal.tasks = [
      { slug: 'booking-form', title: 'Booking form', role: 'builder', stage: 'build', proves: [0, 1] },
      { slug: 'release', title: 'Prepare the release', role: 'builder', stage: 'ship' },
    ];
    const file = path.join(workspace, 'proposal-ask.json');
    const give = (doc, ...words) => {
      fs.writeFileSync(file, JSON.stringify(doc));
      try { return JSON.parse(orch('factory', ...words, '--file', file, '--json')); } finally { fs.unlinkSync(file); }
    };
    const order = JSON.parse(orch('factory', 'idea', 'Lunch page', '--json')).order;
    orchAsPerson('answer', order, give(proposal, 'propose', order).question, 'Start', '--via', 'dashboard');
    orch('factory', 'next', order, '--json');
    const task = JSON.parse(orch('factory', 'crew', 'add', order, 'booking-form', '--json')).ticket;
    orchAsPerson('ticket', 'status', task, 'done');
    give({ schema: 'orch.factory.proposal/1', kind: 'stop', stage: 'build', items: [{ title: 'Button colour', tag: 'taste' }] }, 'stop', order);

    slowOk(/^\/addon\/factory\/api\/(order\/t_[a-z0-9]+(\/stop\/1\/scan)?|home)$/);
    await open('#addon/factory');
    const start = page.locator('[data-key="page-start"]');
    await start.waitFor({ timeout: 60000 });
    await act('addon.start', () => start.click());
    await until(s => (s.services || []).some(x => x.addon === 'factory' && x.running === true), 'Factory running');
    await reload();
    await open('#addon/factory/#/order/' + order + '/stop/1');
    const frame = page.frameLocator('iframe.embed');
    const ask = frame.getByRole('button', { name: 'Ask another workspace' });
    await ask.waitFor({ timeout: 60000 }).catch(async () => { throw new Error('no Ask button at the stop:\n' + (await frame.locator('body').innerText()).slice(0, 600)); });
    await ask.click();
    const dialog = frame.locator('dialog');
    const send = dialog.getByRole('button', { name: 'Send' });
    for (const end = Date.now() + 60000; await send.isDisabled() && Date.now() < end;) await page.waitForTimeout(500);
    await shot('factory-ask-dialog');
    await act('addon.act', () => send.click());
    const refused = dialog.getByRole('alert');
    for (const end = Date.now() + 60000; await dialog.count() && !(await refused.isVisible()) && Date.now() < end;) await page.waitForTimeout(500);
    must(await dialog.count() === 0, 'Send did not go through: ' + (await dialog.count() ? await refused.innerText() : ''));
    const asked = JSON.parse(orch('ticket', 'list', '--all', '--ext', 'factory', '--json')).find(t => t.ext.factory.role === 'ask');
    must(asked && asked.parent === order, 'there is no ask ticket under the order');
    const inChat = s => (s.groups?.hosted || []).find(g => g.ticket === asked.id && JSON.stringify(g).includes('ws_kitchen001'));
    await until(inChat, 'Kitchen in the chat of the ask');
    await reload();
    const row = frame.locator('.list-row', { hasText: 'Kitchen' }).first();
    await row.waitFor({ timeout: 60000 });
    must(!/Failed|Partly sent/.test(await row.innerText()), 'the stop says the ask did not go out: ' + await row.innerText());
    await shot('factory-ask-sent');
    // ORCH-6913: only the person's own decision is on their list, with the line that Kitchen was asked
    await open('#home');
    const own = page.locator('[data-need-row]').filter({ hasText: 'Button colour' });
    await own.getByText('Kitchen was asked, no answer yet').waitFor({ timeout: 60000 }).catch(async () => { throw new Error('Home does not say Kitchen was asked:\n' + (await text()).slice(0, 900)); });
    must(!(await page.locator('[data-need-row]').filter({ hasText: 'What would you change before this ships?' }).count()), 'the question for Kitchen stands under Needs you here');
    await shot('factory-ask-home');
    orchAsPerson('stop');
    await open('#home');
    await addonOff('factory');
  },
};
