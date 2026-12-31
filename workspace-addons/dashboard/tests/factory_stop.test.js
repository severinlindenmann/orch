'use strict';
// ORCH-6916 (the owner's yes on 31 Dec): the question of a Factory stop, as the dashboard hands it to the question card.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const helpers = require(path.join(WEB, 'helpers.js'));
const plain = v => JSON.parse(JSON.stringify(v));

function mounted(q, context) {
  const got = [], ticket = {id:'t_abc1234', title:'Flyer', questions:[{id:'q1', kind:'factory:stop', text:q.title}]};
  const ctx = {window:{DashHelpers:helpers, QuestionCard:{mount:(host, question) => { got.push(question); return {}; }}, orch:{}}, document:{addEventListener(){}}, addEventListener(){}, array:v => Array.isArray(v) ? v : [],
    clean:v => String(v ?? ''), snapshot:false, locks:new Set(), mounts:new Map(), sends:new Map(), ticketOf:() => ticket, localStorage:{getItem:() => null, setItem(){}}};
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/ticket.js'), 'utf8'), ctx);
  ctx.mountQuestion({querySelector:() => null, dataset:{}}, {ticket:ticket.id, id:'q1', text:'', ...q}, context);
  return plain(got[0]);
}
const options = [{text:'Ship it', suggested:true}, {text:'Send back', suggested:false}];

test('Send back at a stop asks what should change, also where the row does not say the kind', () => {
  for (const kind of ['factory:stop', undefined]) {
    const got = mounted({title:'Stop at ship. Decide: Flyer (Stop 1)', kind, options});
    assert.deepEqual(got.options.map(o => [o.text, !!o.ask]), [['Ship it', false], ['Send back', true]]);
    assert.deepEqual(got.options[1].ask, {label:'What should change? You can leave it empty.', prefix:'Send back: '});
  }
  // Factory takes exactly this prefix off again
  assert.match(fs.readFileSync(path.join(__dirname, '../../factory/src/orch_factory/flow.py'), 'utf8'), /^SENT_BACK = "Send back: "/m);
  assert.equal(mounted({title:'Which?', kind:'plain', options}).options[1].ask, undefined, 'only a Factory stop');
});
