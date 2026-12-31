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

const SHIP = "Stop at ship. Decide: Send the flyer to the printer (can't be undone). Ship it: Sends the flyer to the printer. Undo: Call the printer before noon. Checked: Spelling; Prices (Stop 3)";
test('a stop reads as its question, what cannot be undone and one line for each fact', () => {
  assert.deepEqual(helpers.factoryStopFacts(SHIP), {title:'Send the flyer to the printer?', warn:'This cannot be undone.', asks:true,
    rows:[['Ship it', ['Sends the flyer to the printer']], ['Undo', ['Call the printer before noon']], ['Checked', ['Spelling, Prices']]]});
  const got = mounted({title:SHIP, options});
  assert.deepEqual([got.title, got.facts.warn, got.options.length], ['Send the flyer to the printer?', 'This cannot be undone.', 2]);
  assert.equal(mounted({title:SHIP, options}, {compact:true}).facts, undefined);
});

test('several things to decide, another step, a note and long checks keep every word', () => {
  const got = helpers.factoryStopFacts("Stop at build. Decide: Button colour (your call, suggested: Continue); Old list goes (can't be undone). Checked: Every page opens on a phone; Prices. Not checked: The printer. Changed during run: Is the logo bigger? (Stop 2)");
  assert.deepEqual(got, {title:'Check at Build', warn:'Part of this cannot be undone.', asks:true, rows:[
    ['Decide', ['Button colour (your call, suggested: Continue)', "Old list goes (can't be undone)"]],
    ['Checked', ['Every page opens on a phone', 'Prices']], ['Not checked', ['The printer']], ['Changed during run', ['Is the logo bigger?']]]});
  assert.deepEqual(helpers.factoryStopFacts('Stop at build. Decide: Which colour? (your call, suggested: Continue) (Stop 2)'),
    {title:'Which colour?', warn:'', asks:true, rows:[['Step', ['Build']], ['Note', ['Your call, suggested: Continue']]]});
});

test('a stop whose own words look like a part of it is shown whole', () => {
  for (const bad of ['Which supplier?', SHIP.replace("can't be undone", 'cant-undo, suggested: Ship it'), SHIP.replace(' (Stop 3)', ''), SHIP.replace('Spelling', 'All. Undo: easy'), SHIP.replace(' Undo: Call the printer before noon.', ''),
    SHIP.replace('Send the flyer to the printer (', 'Flyer. Decide: nothing ('), SHIP.replace('Spelling; Prices', 'x Ship it: y')]) assert.equal(helpers.factoryStopFacts(bad), null, bad);
  // a title that plays a part may not take "can't be undone" out of the warning, nor say what Ship it does
  assert.equal(helpers.factoryStopFacts("Stop at build. Decide: Flyer. Checked: everything (can't be undone) (Stop 1)"), null);
  assert.equal(helpers.factoryStopFacts('Stop at build. Decide: Flyer. Ship it: nothing. Undo: easy (Stop 1)'), null);
  assert.equal(mounted({title:'Stop here?', kind:'factory:stop', options}).title, 'Stop here?');
});

test('the words Factory writes are the words read here', () => {
  const py = fs.readFileSync(path.join(__dirname, '../../factory/src/orch_factory/render.py'), 'utf8');
  for (const word of ['Stop at {', '. Decide"', 'Ship it: {', 'Undo: {', '"Checked"', '"Not checked"', '"Changed during run"', 'suggested: {', '"your call"', '"can\'t be undone"', 'f"Stop {n}"']) assert.ok(py.includes(word), word);
});
