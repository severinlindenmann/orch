// The web app's screen rules against the shared cases (contracts/vectors/web-app-rules-v1.json). Run: node --test
// relay/web/app/rules.test.js (relay/tests/browser-page/run.sh runs it in CI).
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const path = require('node:path');
const R = require('./rules.js');
const V = require(path.join(__dirname, '../../../contracts/vectors/web-app-rules-v1.json'));

for (const c of V.cases) {
  test(`${c.fn}: ${c.why}`, () => {
    assert.strictEqual(typeof R[c.fn], 'function', 'rules.js has ' + c.fn);
    assert.deepStrictEqual(R[c.fn](...c.args), c.want);
  });
}
