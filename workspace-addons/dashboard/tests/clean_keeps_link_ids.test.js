// ORCH-3353: clean() hides ids in shown text but keeps an id that is part of a link, so a shared file link in a
// task title (https://<publish>/f/f_<id>#k=<key>) still opens.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const app = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');

function load() {
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(app.slice(app.indexOf('const cleanIds ='), app.indexOf('\n', app.indexOf('const clean ='))).replace(/const /g, 'var ') + ';var showWs=v=>String(v||"");var TAG_HEAD=/^$/;var TAG_TAIL=/^$/;', ctx);
  return ctx;
}

test('a shared file link keeps its f_ id', () => {
  const { clean } = load();
  const link = 'https://publish.example.test/f/f_9q2wX7kd#k=abcDEF123';
  assert.equal(clean(`Send the deck ${link}`), `Send the deck ${link}`);
  assert.equal(clean(`${link} to Ana`), `${link} to Ana`);
});

test('ids outside a link are still hidden', () => {
  const { clean } = load();
  assert.equal(clean('Review t_8k1847ab now'), 'Review  now');
  assert.equal(clean('f_9q2wX7kd and https://x.test/a/t_abcd1234 too'), 'and https://x.test/a/t_abcd1234 too');
});
