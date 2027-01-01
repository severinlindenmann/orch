'use strict';
// ORCH-6223 (the owner picked look B): which group of the Inbox list an item is in, its buttons, and the picked bar.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/inbox.js'), 'utf8');
const h = (tag, attrs = {}, ...kids) => ({tag, attrs, style:{setProperty() {}}, children:kids.flat(Infinity).filter(x => x != null && x !== false)});
const text = n => !n ? '' : typeof n === 'string' ? n : (n.children || []).map(text).join('');
const all = (n, test) => !n || typeof n === 'string' ? [] : [...(test(n) ? [n] : []), ...(n.children || []).flatMap(k => all(k, test))];
const buttons = n => all(n, x => x.tag === 'button').map(text);
function ctx(groups, more = {}) {
  const opened = [];
  const c = {h, clean:v => String(v ?? ''), time:() => 'today 09:14', iconEl:() => null, ticketOf:id => ({t_aaaaaa:{key:'PIL-1', title:'Spring flyer'}})[id],
    route:() => ({kind:'other'}), document:{addEventListener() {}}, location:{hash:''}, render() {}, opened,
    window:{UI:{bulkBar:o => o}, orch:{open:d => opened.push(d)}}, dialog:() => { const d = h('dialog'); d.append = (...k) => d.children.push(...k); d.addEventListener = () => {}; return {d, actions:h('div')}; }};
  vm.createContext(c);
  vm.runInContext(src + '\nthis.inboxUi = inboxUi;', c);
  c.inboxUi.data.set('waiting', {groups, spaces:[{id:'s_one', name:'Marketing', level:'sort'}], counts:{}, gatekeeper:true, ...more});
  return c;
}
const item = (n, more = {}) => ({id:'m_' + String(n).repeat(16), text:'Words ' + n, files:[], ...more});
const space = (state, more = {}) => ({space:{id:'s_one', name:'Marketing', state, ...more}});
const drop = (id, ...items) => ({batch:id, source:'mail', from:'anna@example.com', items});
const row = (c, g) => c.inboxRow(c.inboxByState({...g})[0]);

test('a blocked item has only Let it through and Delete, and says why', () => {
  const g = drop('b_one111', item(1, {keeper:{verdict:'blocked', words:'commands to run'}})), c = ctx([g]);
  const r = row(c, g);
  assert.match(text(r), /Blocked by Gatekeeper.*Commands to run\. Nothing was done with it\./);
  assert.deepEqual(all(r, n => n.attrs['data-inbox-act'] && n.attrs['data-inbox-act'] !== 'open').map(text), ['Let it through', 'Delete']);
  assert.equal(all(r, n => n.attrs['data-inbox-pick']).length, 0);
});

test('a drop with one blocked part is two rows, so the rest can go on', () => {
  const c = ctx([]), rows = c.inboxByState(drop('b_one111', item(1), item(2, {keeper:{verdict:'blocked'}})));
  assert.equal(rows.map(g => c.inboxState(g.items[0])).sort().join(' '), 'blocked click');
  assert.equal(new Set(rows.map(g => g.batch)).size, 2);
});

test('what a space says decides the main button', () => {
  const cases = [
    [space('waiting'), /Sorting/, 'Take it back'],
    [space('suggested', {to:{id:'t_aaaaaa', key:'PIL-1'}}), /Marketing suggestsPIL-1Spring flyer/, 'Put on PIL-1'],
    [space('suggested', {title:'Kitchen enquiry'}), /New ticket: Kitchen enquiry/, 'Make this ticket'],
    [space('unsure', {maybe:[{id:'t_aaaaaa', key:'PIL-1'}], why:'two fit'}), /Marketing is not sure: two fit\./, 'PIL-1 Spring flyer'],
    [space('error', {why:'the space is gone'}), /Not sorted.*The space is gone\./, 'Try again'],
    [{space_proposed:{id:'s_one'}}, /ProposedMarketing/, 'Put in Marketing'],
    [{}, /No proposal/, 'Make ticket and start']];
  for (const [more, says, main] of cases) {
    const g = drop('b_one111', item(1, more)), r = row(ctx([g]), g);
    assert.match(text(r), says);
    assert.ok(buttons(r).includes(main), main);
  }
});

test('a space set to Sort and start says what it does, and Came in says what became of the helper', () => {
  const start = [{id:'s_one', name:'Marketing', level:'start'}];
  assert.match(ctx([], {spaces:start, starts:true}).inboxLevelSay(start[0]), /starts its helper, at most 10 a day\. When it is not sure, its lead helper decides\.$/);
  assert.match(ctx([], {spaces:start, starts:true, gatekeeper:false}).inboxLevelSay(start[0]), /only with the Gatekeeper on\.$/);
  assert.match(ctx([], {spaces:start, starts:false}).inboxLevelSay(start[0]), /No helper starts while Start tickets by themselves is off\.$/);
  assert.match(ctx([]).inboxLevelSay({name:'Marketing', level:'sort'}), /It starts no helper\.$/);
  const came = more => text(ctx([]).inboxCameRow(drop('b_one111', item(1, {...space('done', {why:'the flyer', ...more}), ticket:{id:'t_aaaaaa', key:'PIL-1'}}))));
  assert.match(came({start:'started'}), /The flyer\. Its helper started\./);
  assert.match(came({start:'no', start_why:'a person holds it'}), /No helper started: a person holds it\./);
  assert.doesNotMatch(came({}), /helper/);
  const g = drop('b_one111', item(1, space('unsure', {why:'two fit', lead:'has'})));
  assert.match(text(row(ctx([g]), g)), /two fit\. Its lead helper looks at it\./);
});

test('Somewhere else takes an item back from a space that is not sure', () => {
  const g = drop('b_one111', item(1, space('unsure')));
  assert.ok(buttons(row(ctx([g]), g)).includes('Take it back'));
  const free = drop('b_two222', item(2));
  assert.ok(!buttons(row(ctx([free]), free)).includes('Take it back'));
});

test('an item blocked after it was picked is not in the bar', () => {
  const c = ctx([drop('b_one111', item(1)), drop('b_two222', item(2, {keeper:{verdict:'blocked'}}))]);
  c.inboxUi.picked.add(item(1).id); c.inboxUi.picked.add(item(2).id);
  assert.equal(c.inboxBar().count, 1);
});

test('a row under Came in opens, without buttons for an item on a ticket', () => {
  const c = ctx([]);
  c.inboxUi.data.set('came', {groups:[drop('b_one111', item(1, {...space('done'), ticket:{id:'t_aaaaaa', key:'PIL-1'}}))]});
  c.inboxOpen(item(1).id);
  assert.equal(c.opened.length, 1);
  assert.deepEqual(buttons(c.opened[0]), []);
});

test('full test: the number of a section counts its items, as the menu does, not the drops they came in', () => {
  const c = ctx([]), list = c.inboxList([drop('b_one111', item(1), item(2)), drop('b_two222', item(3))]);
  assert.deepEqual(all(list, n => n.attrs.className === 'count-n').map(text), ['3']);
});

test('ORCH-7007: a mail that says its address is offered by address, or by its sender there, never by the script', () => {
  const g = {...drop('b_one111', item(1, {mail_to:'trip@me.example', mail_from:'booking@x.example'})), from:'Mail script'}, c = ctx([g]);
  assert.match(c.inboxRowFrom(g), /to trip@me\.example/);
  c.inboxUi.offer = {item:g.items[0].id, source:'mail', who:'trip@me.example', to:'trip@me.example', sender:'booking@x.example', space:'s_one', name:'Trip', done:false};
  const o = c.inboxOffer(g);
  assert.match(text(o), /Next time too\? Mail to trip@me\.example then goes to Trip/);
  assert.deepEqual(buttons(o), ['Always for this address', 'Only from this sender', 'Not now']);
  Object.assign(c.inboxUi.offer, {done:true, only:true});
  assert.match(text(c.inboxOffer(g)), /mail to trip@me\.example from booking@x\.example goes to Trip/);
  assert.equal(c.inboxMailTo({items:[{mail_to:'?'}]}), '');
  assert.equal(c.inboxMailTo({items:[{mail_to:'a@x.example'}, {mail_to:'b@x.example'}]}), '');
});

test('ORCH-7007: Settings lists each address, its senders and what waits', () => {
  const d = {addresses:[{to:'a@me.example', waiting:2, space:null, senders:[{sender:'s@x.example', space:'s_one'}]}], unreadable_to:1, spaces:[{id:'s_one', name:'Marketing'}], rules:[]};
  const c = ctx([], {sort_on:[]}); c.inboxMay = () => true;
  const t = text(c.inboxAddresses(d));
  assert.match(t, /a@me\.example2 mails wait/);
  assert.match(t, /s@x\.exampleOnly this sender, to a@me\.example/);
  assert.match(t, /1 mail waits with an address orch cannot read/);
  assert.equal(c.inboxAddresses({...d, addresses:[], unreadable_to:0}), null);
});
