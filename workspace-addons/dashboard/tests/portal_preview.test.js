// The mockup's relay and publish admin previews had no workspace look (ORCH-6598): the servers send look-bundle.js as
// /admin/look.js, the previews loaded look.js, which stops at once without its data. Every page then had a script error
// and a workspace's panel no icon and colour to pick.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '../../..');

for (const part of ['relay', 'publish']) {
  test(`the ${part} preview loads a workspace look that runs by itself`, async () => {
    const preview = fs.readFileSync(path.join(ROOT, 'workspace-addons/dashboard/mockup', part, 'portal-preview.js'), 'utf8');
    let written = '';
    const document = { open() {}, close() {}, write: s => { written = s; }, querySelector: () => ({}) };
    const fetch = async u => ({ ok: true, text: async () => fs.readFileSync(path.join(ROOT, new URL(u).pathname), 'utf8') });
    const location = { href: `http://demo.test/workspace-addons/dashboard/mockup/${part}/portal.html` };
    await vm.runInNewContext(preview.trim().replace(/;$/, ''), { document, fetch, location, URL, Error });
    const look = [...written.matchAll(/<script src="([^"]+)"/g)].map(m => new URL(m[1], location.href).pathname).filter(p => /look/.test(p));
    assert.equal(look.length, 1, 'the page loads its look once');
    const window = {};
    vm.runInNewContext(fs.readFileSync(path.join(ROOT, look[0]), 'utf8'), { window, TextEncoder });
    assert.ok(Object.keys(window).some(k => k !== 'ORCH_LOOK_DATA'), 'the look is there for the page');
  });
}
