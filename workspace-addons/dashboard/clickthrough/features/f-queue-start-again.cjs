// ORCH-6915: a merge queue that stopped has one button below the sentence, Start it again. The set login has no sign-in
// here, so the click starts nothing and says so: no runner of the click-through asks GitHub.
const fs = require('node:fs');
const path = require('node:path');

module.exports = {
  name: 'Pull requests: a stopped merge queue has the button Start it again',
  covers: ['addon.act'],
  async run({ page, act, open, must, workspace, addonOn, addonOff, shot }) {
    const config = path.join(workspace, '.orch', 'config.toml'), was = fs.existsSync(config) ? fs.readFileSync(config, 'utf8') : null;
    const folder = path.join(workspace, '.orch', 'addons', 'pull-requests'), queue = path.join(folder, 'queue.json');
    const old = fs.existsSync(queue) ? fs.readFileSync(queue, 'utf8') : null;
    await open('#home');
    try {
      await addonOn('pull-requests');
      fs.appendFileSync(config, '\n[pull_requests]\nlogin = "nobody-signed-in"\n');
      fs.mkdirSync(folder, { recursive: true });
      const row = n => ({ url: 'https://github.com/standin/lunch/pull/' + n, repo: 'standin/lunch', number: n, ticket: null, by: 'agent:t',
        added: '2026-12-01T08:00:00Z', state: 'waiting', why: 'waiting in line', base: 'develop', login: 'nobody-signed-in' });
      fs.writeFileSync(queue, JSON.stringify({ entries: [row(2), row(3)] }));
      await open('#addon/pull-requests');
      const stage = page.locator('.flow-stage', { hasText: 'The merge queue has stopped.' });
      await stage.waitFor({ timeout: 30000 });
      const again = stage.getByRole('button', { name: 'Start it again' });
      const [words, button] = [await stage.locator('.flow-text').boundingBox(), await again.boundingBox()];
      must(button.y >= words.y + words.height, 'the button is not below the sentence');
      await shot('queue-start-again');
      const said = await act('addon.act', () => again.click(), { refused: true });
      must(/no sign-in for nobody-signed-in/.test(said.text), 'the click does not say why it did not start: ' + said.text);
    } finally {
      if (old === null) fs.rmSync(queue, { force: true }); else fs.writeFileSync(queue, old);
      if (was === null) fs.rmSync(config, { force: true }); else fs.writeFileSync(config, was);
      await addonOff('pull-requests');
    }
  },
};
