// Chat, draft E part two (ORCH-4588): what a pick says it does and did, the "@" and "#" triggers, the line of a chat
// that works on a ticket, the meter's words, money and what Auto chose. The plain functions of pages/chatwork.js.
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const cw = require(path.join(__dirname, '../src/orch_dashboard/web/pages/chatwork.js'));

test('a pick says what it will do, and never promises a tell without a phone', () => {
  assert.equal(cw.cwDoes({kind:'person', label:'Anna', can_tell:true}), 'Anna gets told');
  assert.equal(cw.cwDoes({kind:'person', label:'Anna', can_tell:false, relay:true}), 'Anna has no phone to tell');
  assert.equal(cw.cwDoes({kind:'person', label:'Anna', can_tell:false, relay:false}), 'Anna is not told', 'no relay: no word about phones');
  assert.equal(cw.cwDid({kind:'person', label:'Anna', result:'no_relay'}), 'Anna was not told');
  assert.equal(cw.cwDoes({kind:'helper', label:'Empty helper 2'}), 'Empty helper 2 is asked too');
  assert.equal(cw.cwDoes({kind:'ticket', label:'ORCH-12'}), 'The helper gets the context of ORCH-12');
});

test('a sent pick says what it did', () => {
  assert.equal(cw.cwDid({label:'Anna', result:'told'}), 'Anna was told');
  assert.equal(cw.cwDid({label:'Anna', result:'not_told'}), 'Anna could not be told');
  assert.equal(cw.cwDid({label:'ORCH-12', result:'context'}), 'The helper got the context of ORCH-12');
  assert.equal(cw.cwDid({label:'Writer', result:'asked'}), 'Writer was asked too');
});

test('"@" and "#" open their list only at a word start', () => {
  assert.deepEqual(cw.cwTrigger('Can you ask @'), {kind:'at', q:'', at:12});
  assert.deepEqual(cw.cwTrigger('@An'), {kind:'at', q:'An', at:0});
  assert.equal(cw.cwTrigger('mail me at anna@example'), null);
  assert.deepEqual(cw.cwTrigger('#ORCH'), {kind:'work', q:'ORCH', at:0});
  assert.equal(cw.cwTrigger('# Heading'), null);
  assert.equal(cw.cwTrigger('Can you ask @Anna '), null);
});

test('the tinted line says whose ticket and its state', () => {
  assert.equal(cw.cwOnText({kind:'ticket', label:'ORCH-12', owner:'Anna', state:'Review'}), 'Working on ORCH-12 · Anna\u2019s ticket · Review');
  assert.equal(cw.cwOnText({kind:'ticket', label:'ORCH-12', owner:'', state:'Working'}), 'Working on ORCH-12 · Your ticket · Working');
  assert.equal(cw.cwOnText({kind:'space', label:'Website relaunch'}), 'Working on Website relaunch · Space');
  assert.match(cw.cwOnText({kind:'ticket', label:'ORCH-12', gone:true}), /is gone/);
  assert.equal(cw.cwOnText(null), '');
});

test('the meter says how full, fast replies and nothing made up', () => {
  let w = cw.cwMeterWords({pct:62, level:'ok', fast:{left_s:240}});
  assert.equal(w.level, 'Room for a lot more');
  assert.equal(w.fast, 'Fast replies for 4 more min');
  assert.match(w.said, /quicker and cost less/);
  w = cw.cwMeterWords({pct:93, level:'full', fast:{ago_s:130}});
  assert.equal(w.level, 'Almost full');
  assert.equal(w.fast, 'Fast replies ran out 2 min ago');
  assert.equal(w.cold, true);
  w = cw.cwMeterWords({pct:85, level:'soon', fast:null});
  assert.equal(w.level, 'A new chat soon');
  assert.equal(w.fast, '');
});

test('money and what Auto chose', () => {
  assert.equal(cw.cwMoney(1.024), '$1.02');
  assert.equal(cw.cwMoney(0.004), 'less than $0.01');
  assert.equal(cw.cwMoney(undefined), '');
  assert.equal(cw.cwChose('sonnet'), 'fast');
  assert.equal(cw.cwChose('opus'), 'best');
  assert.equal(cw.cwChose(null), '');
});

test('a sent message is split around its mentions, the longer name first', () => {
  const anna = {label:'Anna'}, ann = {label:'Ann'}, t = {label:'ORCH-12'};
  assert.deepEqual(cw.cwSplit('Please tell @Anna that @ORCH-12 is ready, and @Ann too', [ann, anna, t]),
    ['Please tell ', anna, ' that ', t, ' is ready, and ', ann, ' too']);
  assert.deepEqual(cw.cwSplit('no picks', [anna]), ['no picks']);
});

test('a pick taken out of the text is gone, also when a longer name starts the same', () => {
  const ann = {label:'Ann'}, anna = {label:'Anna'}, one = {label:'ORCH-1'}, twelve = {label:'ORCH-12'};
  assert.deepEqual(cw.cwPicked('ask @Anna about @ORCH-12', [ann, anna, one, twelve]), [anna, twelve]);
  assert.deepEqual(cw.cwPicked('ask @Ann and @Anna', [ann, anna]), [ann, anna]);
  assert.deepEqual(cw.cwPicked('see @ORCH-12', [one]), [], 'typed by hand: another ticket');
  assert.deepEqual(cw.cwPicked('@Ann, see @ORCH-1.', [ann, one]), [ann, one]);
  assert.deepEqual(cw.cwPicked('', [ann]), []);
});
