'use strict';
// ORCH-4511 (owner picked draft C): a Space's Files and Links lists: search over name, address and tickets; newest
// first by default; a column orders by itself, ties newest first; day groups Today, Yesterday, This week, Earlier;
// the time in a group is a clock time for today and yesterday, then the kit's day words (UI.stamp).
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const src = fs.readFileSync(path.join(__dirname, '../src/orch_dashboard/web/pages/spaces.js'), 'utf8');
const kit = {}; vm.runInContext(fs.readFileSync(path.join(__dirname, '../../../workspace/src/orch_ui/static/date.js'), 'utf8'), vm.createContext({window:kit}));
const part = src.slice(src.indexOf('const SP_COLS'), src.indexOf('const spOwnerEl'));

function ctx(stored = null) {
  const c = {URL, window:{UI:kit.UI}, spUi:{sort:null, q:{files:'', links:''}}, spArr:v => Array.isArray(v) ? v : [], clean:v => String(v || ''), ticketOf:() => null,
    localStorage:{getItem:() => stored, setItem(k, v) { c.saved = v; }}, render() { c.drawn = (c.drawn || 0) + 1; }};
  vm.createContext(c);
  vm.runInContext(part + '\nthis.api = {spSortOf, spSetSort, spMatches, spSorted, spBucket, spWhen, spItems, spNewest};', c);
  return c;
}
const owner = (key, title) => ({id:key, key, title, todo:false});
const item = (name, at, o = owner('VIK-14', 'Plan'), extra = {}) => ({name, at, size:0, owner:o, also:[], ...extra});

test('search: every word in the name, the address or a ticket key or title', () => {
  const {api} = ctx();
  const x = item('Lebenslauf', 1, owner('VIK-16', 'CV per application'), {url:'https://docs.google.com/document/d/1'});
  assert.ok(api.spMatches(x, 'docs.google'));
  assert.ok(api.spMatches(x, 'vik-16 cv'));
  assert.ok(!api.spMatches(x, 'vik-16 jobs.ch'));
  x.also = [owner('VIK-21', 'Send the letters')];
  assert.ok(api.spMatches(x, 'letters'), 'the other tickets of a link count too');
});

test('newest first by default; a column orders, the same values stay newest first', () => {
  const {api} = ctx();
  const list = [item('b.pdf', 10), item('a.pdf', 30), item('b.pdf', 20)];
  assert.deepEqual(api.spSorted(list, api.spSortOf('files')).map(x => x.at), [30, 20, 10]);
  assert.deepEqual(api.spSorted(list, {key:'name', dir:'asc'}).map(x => x.name + x.at), ['a.pdf30', 'b.pdf20', 'b.pdf10']);
  const t = [item('x', 1, owner('VIK-9', 'z')), item('y', 2, owner('VIK-14', 'a'))];
  assert.deepEqual(api.spSorted(t, {key:'ticket', dir:'asc'}).map(x => x.owner.key), ['VIK-9', 'VIK-14'], 'ticket numbers order as numbers');
});

test('a click on a head orders by it, again flips it; the order is kept per tab', () => {
  const c = ctx(), {api} = c;
  api.spSetSort('links', 'name');
  assert.deepEqual({...api.spSortOf('links')}, {key:'name', dir:'asc'});
  api.spSetSort('links', 'name');
  assert.deepEqual({...api.spSortOf('links')}, {key:'name', dir:'desc'});
  api.spSetSort('links', 'added');
  assert.deepEqual({...api.spSortOf('links')}, {key:'added', dir:'desc'}, 'Added starts newest first');
  assert.ok(api.spNewest('links') && api.spNewest('files'));
  assert.equal(JSON.parse(c.saved).links.key, 'added');
  assert.equal(ctx(JSON.stringify({files:{key:'size', dir:'desc'}, links:{key:'nope', dir:'asc'}})).api.spSortOf('links').key, 'added', 'an unknown column falls back');
});

test('day groups and the time words', () => {
  const {api} = ctx();
  const now = new Date(2026, 11, 18, 15, 30).getTime();  // a Friday
  assert.equal(api.spBucket(new Date(2026, 11, 18, 9, 0).getTime(), now), 'Today');
  assert.equal(api.spBucket(new Date(2026, 11, 17, 23, 0).getTime(), now), 'Yesterday');
  assert.equal(api.spBucket(new Date(2026, 11, 14, 8, 0).getTime(), now), 'This week');
  assert.equal(api.spBucket(new Date(2026, 11, 13, 8, 0).getTime(), now), 'Earlier');
  assert.equal(api.spWhen(new Date(2026, 11, 17, 9, 5).getTime(), now), '09:05');
  assert.equal(api.spWhen(new Date(2026, 11, 15, 9, 5).getTime(), now), 'Tue');
  assert.equal(api.spWhen(new Date(2026, 11, 10, 9, 5).getTime(), now), '10 Dec 2026');
  assert.equal(api.spWhen(new Date(2025, 11, 15, 9, 5).getTime(), now), '15 Dec 2025');
});

test('a link with no title is named by its kind and site', () => {
  const {api} = ctx();
  const d = {tickets:[{id:'t_a', key:'VIK-14', title:'Plan'}], rows:[], links:[{url:'https://www.jobs.ch/x', kind:'page', ticket:'t_a', at:'2026-12-18T10:00:00Z', also:[]},
    {url:'https://github.com/o/r/pull/3', kind:'pr', title:'Only normal pay', ticket:'t_a', at:'', also:[]}]};
  assert.deepEqual(api.spItems(d, 'links').map(x => x.name), ['Page on jobs.ch', 'Only normal pay']);
});
