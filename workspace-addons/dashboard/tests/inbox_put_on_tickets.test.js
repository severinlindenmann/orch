'use strict';
// ORCH-4548 (owner picked A): the Inbox tab "Put on tickets" shows every item put on a ticket, by you or by itself,
// with its ticket. Before, only guesses showed and items put by hand were in no tab.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/inbox.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, style:{setProperty() {}}, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');

function ctx() {
  const c = {h, clean:v => String(v ?? ''), time:() => 'today 09:14', ticketOf:id => ({t_kitch1:{key:'ORCH-12', title:'Kitchen renovation'}})[id],
    route:() => ({kind:'other'}), document:{addEventListener() {}}, window:{}, location:{hash:''}, render() {}};
  vm.createContext(c);
  vm.runInContext(src + '\nthis.inboxUi = inboxUi;', c);
  return c;
}
const ticket = {id:'t_kitch1', key:'ORCH-12'};
const byHand = {id:'m_aaaaaaaaaaaaaaaa', reason:'put', by:'human:severin', ticket, at:'2026-12-18T09:14:00Z', files:[]};
const byAgent = {id:'m_cccccccccccccccc', reason:'put', by:'agent:helper', ticket, at:'2026-12-18T08:00:00Z', files:[]};
const guessed = {id:'m_bbbbbbbbbbbbbbbb', reason:'guess', by:'orch', ticket, at:'2026-12-18T08:02:00Z', guess:{score:87, why:'names the price list'}, files:[]};

test('the tab is called Put on tickets and lists items put by hand too', () => {
  const c = ctx();
  assert.equal(vm.runInContext("INBOX_VIEWS.find(v => v[0] === 'mine')[1]", c), 'Put on tickets');
  c.inboxUi.data.set('put', {groups:[{batch:'b_one111', items:[byHand]}, {batch:'b_two222', items:[guessed]}]});
  const groups = c.inboxGroups('mine');
  assert.deepEqual(groups.map(g => g.items[0].id), [byHand.id, guessed.id]);
});

test('each card says who put it there and links its ticket', () => {
  const c = ctx();
  const mine = c.inboxPutLine({batch:'b_one111', items:[byHand]}, false);
  assert.match(text(mine), /ORCH-12Kitchen renovation/);
  assert.match(text(mine), /Put there by you today 09:14/);
  assert.doesNotMatch(text(mine), /% sure/);
  const auto = c.inboxPutLine({batch:'b_two222', items:[guessed]}, false);
  assert.match(text(auto), /Put there by itself today 09:14 · names the price list/);
  assert.match(text(auto), /87% sure/);
  assert.match(text(c.inboxPutLine({batch:'b_thr333', items:[byAgent]}, false)), /Put there by itself/);
});

test('the empty tab says what shows there', () => {
  const c = ctx();
  assert.match(text(c.inboxEmpty('mine')), /Nothing was put on a ticket lately\./);
});
