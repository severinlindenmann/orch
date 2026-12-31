// ORCH-5204: sharing a big file may run longer than a browser keeps the call open. The page then looks at the click
// for as long as it runs, and still gives up on one that never answers.
'use strict';
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/app.js'), 'utf8');
const from = src.indexOf('async function actLost(');
const body = src.slice(from, src.indexOf('\n}\n', from) + 2);

function lost(states) {
  let asked = 0;
  const fetch = async url => {
    if (url.startsWith('/api/state')) return {ok:false};
    const st = states[Math.min(asked++, states.length - 1)];
    if (!st) throw new Error('down');
    return {ok:true, json:async () => st};
  };
  const make = new Function('fetch', 'accept', 'state', 'LOST_UNKNOWN', 'LOST_NOT_DONE', body + '; return actLost;');
  return {run:make(fetch, () => {}, {}, 'unknown', 'not done'), asked:() => asked};
}
const running = n => Array(n).fill({state:'running'});

test('a long click is followed until it is done', async () => {
  const l = lost([...running(60), {state:'done', reply:{}}]);
  assert.equal((await l.run('a', 'b', true, 5, 0)).ok, true);
  assert.equal(l.asked(), 61);
});

test('another click is given up after its tries, a long one too when nothing answers', async () => {
  assert.equal((await lost(running(60)).run('a', 'b', false, 5, 0)).lost, 'unknown');
  const down = lost([null]);
  assert.equal((await down.run('a', 'b', true, 5, 0)).lost, 'unknown');
  assert.equal(down.asked(), 5);
});
