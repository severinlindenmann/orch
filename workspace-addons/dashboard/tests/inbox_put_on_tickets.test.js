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

test('one drop on two tickets is a card per ticket, and Take back takes only that ticket’s items', () => {
  const c = ctx();
  const other = {...byAgent, ticket:{id:'t_bath22', key:'ORCH-13'}};
  c.inboxUi.data.set('put', {groups:[{batch:'b_one111', items:[byHand, other, guessed]}]});
  const groups = c.inboxGroups('mine');
  assert.deepEqual(groups.map(g => g.items.map(it => it.id).join(' ')), [byHand.id + ' ' + guessed.id, other.id]);
  assert.equal(new Set(groups.map(g => g.batch)).size, 2);  // each card has its own key
  assert.ok(groups.every(g => g.drop === 'b_one111'));
  const second = c.inboxPutLine(groups[1], false);
  assert.match(text(second), /ORCH-13/);
  assert.equal(all(second, n => n.attrs['data-inbox-act'] === 'back')[0].attrs['data-items'], other.id);
});

test('the empty tab says what shows there', () => {
  const c = ctx();
  assert.match(text(c.inboxEmpty('mine')), /Nothing was put on a ticket lately\./);
});

// ORCH-4547 (the owner on q1): Settings > Inbox is open from the start for every source
const all = (n, test) => !n || typeof n === 'string' ? [] : [...(test(n) ? [n] : []), ...(n.children || []).flatMap(k => all(k, test))];
function settings(data) {
  const c = ctx();
  Object.assign(c, {iconEl:() => null, skeletonFor:() => null, inboxLoad:async () => {}, inboxMeter:() => null});
  c.inboxUi.data.set('waiting', {decisions:{}, sort_on:[], sure:{default:80, by_source:{}}, counts:{}, ...data});
  const row = key => all(c.inboxSettingsPanel(), n => n.attrs['data-key'] === 'source-' + key)[0];
  return {c, row};
}

test('no source is locked, with no decisions yet', () => {
  const {row} = settings({});
  for (const key of ['phone', 'computer', 'mail', 'webhook', 'apps']) {
    const buttons = all(row(key), n => n.tag === 'button');
    assert.equal(buttons.length, key === 'mail' || key === 'webhook' ? 1 : 5, key);
    assert.ok(buttons.every(b => !b.attrs.disabled), key + ' is locked');
    assert.doesNotMatch(text(row(key)), /unlock/);
  }
  assert.match(text(row('mail')), /Only a clear booking code/);
});

test('the safety note shows only in the row just turned on, and a lower level only after 30 decisions', () => {
  const {c, row} = settings({sort_on:['mail', 'webhook'], decisions:{mail:{decided:5, accepted:5}, phone:{decided:30, accepted:29}}});
  assert.doesNotMatch(text(row('mail')), /can be faked/);
  assert.doesNotMatch(text(row('mail')), /lower the level/);
  assert.match(text(row('phone')), /lower the level/);
  c.inboxUi.note = 'mail';
  assert.match(text(row('mail')), /A sender can be faked\./);
  assert.doesNotMatch(text(row('webhook')), /can be faked/);
});

// ORCH-5418: the row Other apps is two sources (tool, workspace) and the level is kept for workspace only
test('a level saved for Other apps shows as chosen, and is what a lower level is offered from', () => {
  const chosen = row => all(row, n => n.attrs.role === 'radio' && n.attrs['aria-checked'] === 'true').map(text);
  const lots = {workspace:{decided:30, accepted:30}};
  const at = by_source => settings({decisions:lots, sure:{default:80, by_source}}).row('apps');
  assert.deepEqual(chosen(at({workspace:70})), ['70%']);
  assert.match(text(at({workspace:70})), /Set 60%/);
  assert.doesNotMatch(text(at({workspace:60})), /lower the level/);
  assert.deepEqual(chosen(at({})), ['80%']);
});

test('the page and the command say the same safety note', () => {
  const py = fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch/inbox_drop.py'), 'utf8');
  const said = /OUTSIDE_NOTE = \(([\s\S]*?)\n\)/.exec(py)[1].match(/"[^"]*"/g).map(s => s.slice(1, -1)).join('');
  assert.equal(vm.runInContext('INBOX_OUTSIDE_NOTE', ctx()), said);
});

test('each note has its own name for a screen reader: its first words, not only "Note" (ORCH-5422)', () => {
  const c = ctx();
  c.iconEl = () => null;
  const g = {batch:'b_say111', items:[{id:'m_1', text:'Counter three\nmetres twenty', files:[]}, {id:'m_2', text:'Print the price list ' + 'and more '.repeat(20), files:[]}, {id:'m_3', files:[{name:'counter.txt'}], text:'def'}]};
  const labels = i => (c.inboxTile(g, g.items[i], 'waiting').children || []).map(n => n.attrs['aria-label']);
  assert.deepEqual(labels(0), ['Select Note: Counter three metres twenty', 'Open Note: Counter three metres twenty']);
  assert.match(labels(1)[0], /^Select Note: Print the price list .{10,50}…$/, 'a long note is cut');
  assert.deepEqual(labels(2), ['Select counter.txt', 'Open counter.txt'], 'a file keeps its name');
});

test('a drop of which one file was refused says so, never "3 files in the Inbox" (ORCH-6226)', async () => {
  const said = [];
  const c = ctx();
  c.window.orch = {toast:(words, kind) => said.push([words, kind])};
  c.FileReader = class { readAsDataURL() { this.result = 'data:;base64,YQ=='; this.onload(); } };
  c.act = async () => ({ok:true, state:{drop_result:{failed:['c.txt is over 25 MB. Choose a smaller file.']}}});
  vm.runInContext('inboxShow = () => {}; inboxReload = () => {};', c);
  const f = name => ({name, size:1});
  await c.inboxDropFiles([f('a.txt'), f('b.txt'), f('c.txt')], '');
  assert.deepEqual(said, [['1 of 3 not added: c.txt is over 25 MB. Choose a smaller file.', 'error']]);
  c.act = async () => ({ok:true, state:{drop_result:{failed:[]}}});
  await c.inboxDropFiles([f('a.txt'), f('b.txt'), f('c.txt')], '');
  assert.deepEqual(said[1], ['3 files in the Inbox', 'ok']);
});
