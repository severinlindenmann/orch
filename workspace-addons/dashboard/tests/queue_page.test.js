'use strict';
// ORCH-4959: the Queue tab names every ticket by its title (never its internal id), lists each ticket once and shows
// no cron text; the Triage menu opens in the top layer, inside the screen.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const helpers = require(path.join(WEB, 'helpers.js'));
const h = (tag, attrs = {}, ...kids) => ({tag, attrs:attrs || {}, children:kids.flat(Infinity).filter(x => x != null && x !== false), style:{setProperty(){}}});
const text = n => typeof n === 'string' ? n : (n?.children || []).map(text).join(' ');
const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];

function body(data) {
  const c = {h, snapshot:false, fragment:(...k) => h('fragment', {}, k), iconEl:() => null, href:id => '#ticket/' + id, window:{DashHelpers:helpers}};
  vm.createContext(c); vm.runInContext(fs.readFileSync(path.join(WEB, 'pages/queue.js'), 'utf8'), c);
  return c.queueBody({running:[], line:[], after:[], timed:[], needs:[], wont:[], backlog:0, ...data});
}
const names = tree => nodes(tree).filter(n => n.attrs.className === 'queue-t').map(text);
const card = (tree, id) => nodes(tree).find(n => n.attrs['data-key'] === 'queue-card-' + id);
const once = tree => { const all = names(tree); assert.deepEqual(all, [...new Set(all)], 'a ticket is listed twice'); assert.ok(!all.some(x => /^t_/.test(x)), 'an id is shown: ' + all); return all; };
const t = (id, more = {}) => ({id:'t_' + id, key:'K-' + id, title:'Ticket ' + id, ...more});
const after = (id, on, more = {}) => t(id, {on:'t_' + on, on_key:'t_' + on, on_title:'Ticket ' + on, event:'review', ...more});

test('a ticket that is not on the page has its title, once, with all that wait for it under it', () => {
  const tree = body({after:[after('b', 'a'), after('c', 'a'), after('d', 'b')]});
  assert.deepEqual(once(tree), ['Ticket a', 'Ticket b', 'Ticket d', 'Ticket c']);
  assert.match(text(card(tree, 'after')), /not in line 2/);
  assert.equal(nodes(tree).find(n => n.tag === 'ul').attrs['aria-label'], 'Starts after Ticket a');
});
test('a ticket that is gone or in another workspace has words and no link, never an id', () => {
  const tree = body({after:[after('b', 'gone', {on:null, on_title:''}), after('c', 'x', {on:null, on_key:'MKT-7', on_title:'MKT-7'})]});
  assert.deepEqual(once(tree), ['Another ticket', 'Ticket b', 'MKT-7', 'Ticket c']);
  assert.deepEqual(nodes(tree).filter(n => n.tag === 'a').map(n => n.attrs.href), ['#ticket/t_b', '#ticket/t_c']);
});
test('a chain at a set time, or after a ticket with a question, is not listed a second time', () => {
  const tree = body({timed:[t('a', {at:null, repeat:null})], needs:[t('q', {why:'question'})], after:[after('b', 'a'), after('c', 'b'), after('d', 'q')]});
  assert.deepEqual(once(tree), ['Ticket q', 'Ticket d', 'Ticket a', 'Ticket b', 'Ticket c']);
  assert.equal(card(tree, 'after'), undefined);
});
test('a stopped ticket that others wait for stands with them and keeps Resume, not again in the fold', () => {
  const tree = body({wont:[t('s', {kind:'stopped'}), t('p', {kind:'person'})], after:[after('b', 's')]});
  assert.deepEqual(once(tree), ['Ticket s', 'Ticket b', 'Ticket p']);
  assert.match(text(card(tree, 'after')), /stopped by you .*Resume/);
  assert.match(text(tree), /Won’t start by itself \( 1 \)|Won’t start by itself \(1\)/);
});
test('a repeat is a plain sentence, never the cron line', () => {
  const says = repeat => text(body({timed:[t('a', {repeat, at:null})]}));
  assert.match(says('0 */1 * * *'), /every hour at :00/);
  assert.match(says('0 */6 * * *'), /every 6 hours at :00/);
  for (const odd of ['0 8 * 1 *', '1,31 */5 * * 2', ' 0 8 * 1 * ']) { assert.match(says(odd), /repeats/); assert.ok(!says(odd).includes('*')); }
});
test('a wait for a pull request has words', () => {
  const w = ref => helpers.waitWords({status:'waiting', waiting_on:{kind:'pr', ref}}, []);
  assert.equal(w('https://github.com/o/r/pull/5833'), 'Waits for pull request #5833');
  assert.equal(w(undefined), 'Waits for a pull request');
});
