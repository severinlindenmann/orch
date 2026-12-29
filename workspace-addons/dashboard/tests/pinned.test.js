'use strict';
// ORCH-6227 (owner picked D4): what Home says about pinned tickets, the Pinned tab and a ticket's story.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const WEB = path.join(__dirname, '../src/orch_dashboard/web');
const read = f => fs.readFileSync(path.join(WEB, f), 'utf8');
const helpers = require(path.join(WEB, 'helpers.js'));
const h = (tag, attrs, ...kids) => ({tag, attrs:attrs || {}, children:kids.flat(Infinity).filter(x => x != null && x !== false), style:{setProperty(){}}, addEventListener(){}});
const nodes = n => n && typeof n === 'object' ? [n, ...n.children.flatMap(nodes)] : [];
const text = n => typeof n === 'string' ? n : (n?.children || []).map(text).join('');
const key = (tree, k) => nodes(tree).find(n => n.attrs['data-key'] === k);
const keys = (tree, start) => nodes(tree).map(n => n.attrs['data-key']).filter(k => String(k || '').startsWith(start)).map(k => k.slice(start.length));
const AT = m => new Date(Date.UTC(2026, 11, 26, 9, m)).toISOString();

function page(tickets, extra = {}) {
  const acts = [], toasts = [];
  const c = {h, snapshot:false, console, setTimeout, state:{tickets, counts:null}, window:{DashHelpers:helpers, UI:{pageEmpty:o => h('div', {'data-key':o.dataKey}, o.title, o.text)}, orch:{toast:(...a) => { toasts.push(a); return {remove(){}}; }}},
    array:v => Array.isArray(v) ? v : [], clean:v => String(v || ''), capitalise:v => v[0].toUpperCase() + v.slice(1), iconEl:n => h('svg', {'data-icon':n}), timeOf:v => { const x = Date.parse(v); return isNaN(x) ? null : x; }, render(){},
    questions:t => (t.questions || []).filter(q => !q.answer), shown:t => t, tickets:() => tickets, ticketOf:id => c.state.tickets.find(t => t.id === id), cutLine:(v, n) => String(v).slice(0, n), localStamp:v => v.slice(11, 16), taskTitle:x => x.text,
    isPerson:e => String(e.by || '').startsWith('human:'), conversationList:t => t.history.map(e => ({kind:'event', at:Date.parse(e.at), entry:e, view:{line:e.text}})).sort((a, b) => b.at - a.at), convLine:(t, x) => 'You · ' + x.entry.text,
    outcomeOf:t => t.outcome || {}, ticketHistoryDay:() => 'Today', ticketMovedBy:() => null, ticketIsPaused:() => false, ticketOpenHref:t => '#ticket/' + t.id, href:id => '#ticket/' + id, changeUnavailable:() => false, evidenceFile:() => null,
    act:async (op, args) => { acts.push([op, args]); return {ok:true}; }, actRetry:async (op, make) => { acts.push([op, make()]); return {ok:true}; }, changeError:() => 'no', toastAction(){}, ...extra};
  vm.createContext(c); vm.runInContext(read('pages/pinned.js'), c);
  c.acts = acts; c.toasts = toasts; return c;
}
const t = (id, status, more = {}) => ({id, title:'Ticket ' + id, status, pinned:true, pin_seen:AT(10), updated_at:AT(0), checklist:[], history:[], ...more});
const news = (m, line, by = 'agent:x') => ({at:AT(m), by, text:line});

test('ORCH-6585: a pinned ticket whose helper stopped halfway says so, not Not started', () => {
  const story = stopped => page([t('a', 'ready')], {ticketHelperStopped:() => stopped}).pinnedNow(t('a', 'ready'));
  assert.equal(story(true), 'The helper stopped before it was finished.');
  assert.equal(story(false), 'Not started yet.');
});
test('nothing pinned: no card on Home; the tab says how a ticket gets in', () => {
  const c = page([t('a', 'open', {pinned:undefined})]);
  assert.equal(c.pinnedHome(), null);
  assert.match(text(key(c.pinnedPage(), 'pinned-empty')), /Nothing pinned.*Pin on the ticket itself/);
});
test('Home: the closed one nobody looked at leads, then what asks, then news; the quiet ones are one line', () => {
  const c = page([t('quiet', 'active', {history:[news(5, 'old')]}), t('new', 'active', {history:[news(20, 'finished a task')]}), t('asks', 'active', {questions:[{id:'q1', text:'Jazz or pop?'}]}),
    t('done', 'done', {outcome:{changed:'The party has a date.'}, history:[news(15, 'done')]}), t('mine', 'active', {history:[news(30, 'wrote', 'human:me')]}), t('seen', 'done', {history:[news(5, 'done')]})]);
  const home = c.pinnedHome();
  assert.deepEqual(keys(home, 'pinned-row-'), ['done', 'asks', 'new']);
  assert.match(text(key(home, 'pinned-row-done')), /The party has a date\./);
  assert.match(text(key(home, 'pinned-row-asks')), /Waits for your answer: Jazz or pop\?/);
  assert.match(text(key(home, 'pinned-row-new')), /Finished a task/);
  assert.equal(text(key(home, 'pinned-quiet')), '2 quiet, nothing new: Ticket quiet · Ticket mine →');
});
test('Home never says a ticket twice: what has a row above is left out', () => {
  const home = page([t('asks', 'active', {questions:[{id:'q1', text:'Jazz?'}]})]).pinnedHome(new Set(['asks']));
  assert.deepEqual(keys(home, 'pinned-row-'), []);
  assert.equal(key(home, 'pinned-quiet'), undefined);
});
test('more news than five rows is one link, and never lost', () => {
  const home = page([1, 2, 3, 4, 5, 6, 7].map(i => t('n' + i, 'active', {history:[news(10 + i, 'did it')]}))).pinnedHome();
  assert.equal(keys(home, 'pinned-row-').length, 5);
  assert.match(text(key(home, 'pinned-more')), /^2 more with news/);
});
test('Got it takes a closed ticket off Home up to the newest line shown; the tab keeps it', async () => {
  const c = page([t('done', 'done', {history:[news(15, 'done')]})]);
  await key(c.pinnedHome(), 'pinned-got-done').onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(c.acts)), [['ticket.seen', {ticket:'done', seen:{done:AT(15)}}]]);
  assert.deepEqual(keys(c.pinnedHome(), 'pinned-row-'), []);
  assert.deepEqual(keys(c.pinnedPage(), 'pinned-item-'), ['done']);
  c.state.tickets[0].history.push(news(16, 'opened again'));  // later work is new again
  assert.deepEqual(keys(c.pinnedHome(), 'pinned-row-'), ['done']);
});
test('a save that failed keeps the news', async () => {
  const c = page([t('done', 'done', {history:[news(15, 'done')]})], {act:async () => ({ok:false})});
  await key(c.pinnedHome(), 'pinned-got-done').onclick();
  assert.deepEqual(keys(c.pinnedHome(), 'pinned-row-'), ['done']);
  assert.equal(c.toasts[0][1], 'error');
});
test('the tab: what needs you first, closed ones in their own group; a row opens its story with the last look', () => {
  const c = page([t('run', 'active', {history:[news(5, 'began'), news(20, 'finished a task')], checklist:[{id:'c1', text:'Write the list', done:true}]}), t('rev', 'review'), t('done', 'done', {outcome:{changed:'It works.', why:'It was broken.'}})]);
  assert.deepEqual(keys(c.pinnedPage(), 'pinned-item-'), ['rev', 'run', 'done']);
  assert.match(text(c.pinnedPage()), /Open · 2.*Closed · 1/);
  assert.match(text(key(c.pinnedPage(), 'pinned-line-run')), /New Finished a task/);
  key(c.pinnedPage(), 'pinned-line-run').onclick();
  assert.equal(c.acts[0][0], 'ticket.seen');
  const story = text(key(c.pinnedPage(), 'pinned-story-run'));
  assert.match(story, /Finished a task.*You last looked 09:10.*Began/);
  assert.doesNotMatch(text(key(c.pinnedPage(), 'pinned-line-run')), /New/);
  key(c.pinnedPage(), 'pinned-line-done').onclick();
  assert.match(text(key(c.pinnedPage(), 'pinned-story-done')), /What changedIt works\.WhyIt was broken\./);
});
test('the button pins and says so; it sends nothing about who reviews', async () => {
  const c = page([t('a', 'open', {pinned:undefined, revision:4})]);
  const b = c.pinnedButton(c.state.tickets[0]);
  assert.equal(text(b), 'Pin'); assert.equal(b.attrs['aria-pressed'], 'false');
  await b.onclick();
  assert.deepEqual(JSON.parse(JSON.stringify(c.acts)), [['ticket.edit', {ticket:'a', pinned:true, if_revision:4}]]);
  assert.equal(text(c.pinnedButton(c.state.tickets[0])), 'Pinned');
});
test('a pin that was not saved goes back', async () => {
  const c = page([t('a', 'open', {pinned:undefined})], {actRetry:async () => ({ok:false})});
  await c.pinTicket('a', true);
  assert.ok(!c.state.tickets[0].pinned);
});
