// ORCH-5108: a ticket file is cut in half (a crash, a sync app, a hand edit). Home and Tickets name the file and the fix,
// the ticket's own page says the same, and all of it goes away once the file is whole again.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'A broken ticket file: Home, Tickets and its page say which file and how to fix it',
  covers: ['page:home', 'page:tickets', 'page:ticket'],
  async run({ page, open, must, text, orch, workspace, shot }) {
    const t = JSON.parse(await orch('ticket', 'new', 'Order the napkins', '--json'));
    const file = path.join(workspace, '.orch', 'tickets', t.id + '.json'), whole = fs.readFileSync(file);
    const banner = page.locator('[data-key="broken-files"]');
    try {
      fs.writeFileSync(file, whole.subarray(0, 200));
      for (const at of ['#home', '#tickets']) {
        await open(at);
        await banner.waitFor({ timeout: 20000 });
        const said = await banner.innerText();
        must(said.includes(t.id + '.json') && said.includes('fix the JSON by hand'), at + ' does not name the broken file and its fix');
        await shot(at.slice(1));
      }
      await open('#ticket/' + t.key);
      await page.locator('[data-key="not-found"]').waitFor({ timeout: 20000 });
      const said = await text();
      must(said.includes('This ticket can’t be read') && said.includes(t.id + '.json'), 'the ticket page does not say its file is broken');
      must(!said.includes('This ticket is not here'), 'the ticket page still says the ticket is not here');
      await shot('ticket');
    } finally {
      fs.writeFileSync(file, whole);
    }
    await open('#tickets');
    await banner.waitFor({ state: 'detached', timeout: 20000 });
    await open('#ticket/' + t.key);
    await page.getByText('Order the napkins').first().waitFor({ timeout: 20000 });
  },
};
